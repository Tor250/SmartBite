"""Отдельный read-only экспорт календарного среза в Prometheus, без API приложения."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
from math import isfinite
import signal
import subprocess
import sys
import threading
import time
from zoneinfo import ZoneInfo

TIMEZONE = "Europe/Moscow"
PORT = 9108
SAMPLE_INTERVAL_SECONDS = 60
WORKER_TIMEOUT_SECONDS = 20
MAX_SNAPSHOT_AGE_SECONDS = 180
MAX_WORKER_BYTES = 262144
ZONE = ZoneInfo(TIMEZONE)

OPERATIONS = frozenset({"generate", "clarify", "adjust", "replace", "ai_review"})
MODES = frozenset({"from_products", "preferences"})
PROVIDERS = frozenset({"demo", "gemini", "qwen", "custom"})
OUTCOMES = frozenset({
    "success", "internal_error", "cancelled", "busy", "timeout", "refused",
    "validation_rejected", "provider_http", "network", "invalid_json",
    "invalid_response", "check_unavailable", "provider_response",
})
ACTIONS = ("presented", "saved", "rated", "share_created", "liked", "suitable")
PREFIX = "smartbite_report_"

# Закрытая схема имён и меток не даёт вынести произвольные строки из БД.
METRIC_SCHEMAS = {
    "requests": {},
    "successful_requests": {},
    "success_ratio": {},
    "latency_seconds": {"quantile": frozenset({"0.5", "0.95"})},
    "provider_attempts": {},
    "http_responses": {"code": frozenset({"429", "503"})},
    "token_count": {"type": frozenset({"input", "output", "thought", "total"})},
    "operations": {"operation": OPERATIONS, "mode": MODES, "provider": PROVIDERS, "outcome": OUTCOMES},
    "activity": {"action": frozenset(ACTIONS)},
}
HELP = {
    "requests": "Принятые запросы за текущий календарный день в Москве.",
    "successful_requests": "Успешные запросы текущего календарного среза.",
    "success_ratio": "Доля успешных запросов 0–1; отсутствие знаменателя не равно нулю.",
    "latency_seconds": "Квантили серверной длительности запросов календарного среза, секунды.",
    "provider_attempts": "HTTP-попытки поставщика текущего календарного среза.",
    "http_responses": "Ответы поставщика с указанным кодом в календарном срезе.",
    "token_count": "Только известные токены календарного среза; неизвестное отсутствует.",
    "operations": "Число операций по закрытым категориям в календарном срезе.",
    "activity": "Действия по времени события; это не конверсия одной группы.",
    "last_success_timestamp_seconds": "Unix-время последнего успешно прочитанного среза.",
    "snapshot_age_seconds": "Возраст последнего успешно прочитанного среза, секунды.",
    "read_success": "Последнее чтение успешно и календарный срез свежий: 1, иначе 0.",
}


class ExportError(Exception):
    """Закрытый отказ: наружу не попадают исключения, stderr и данные соединения."""


@dataclass(frozen=True)
class Sample:
    name: str
    labels: tuple[tuple[str, str], ...]
    value: int | float


@dataclass(frozen=True)
class Snapshot:
    day: date
    samples: tuple[Sample, ...]


def _now():
    return datetime.now(timezone.utc)


def _number(value, *, count=False, ratio=False):
    try:
        valid = type(value) in {int, float} and isfinite(value) and value >= 0
    except (OverflowError, TypeError, ValueError):
        valid = False
    if not valid:
        raise ExportError
    if count and (type(value) is not int):
        raise ExportError
    if ratio and value > 1:
        raise ExportError
    return value


def _sample(name, value, **labels):
    schema = METRIC_SCHEMAS.get(name)
    if schema is None or set(labels) != set(schema):
        raise ExportError
    if any(type(value) is not str or value not in schema[key] for key, value in labels.items()):
        raise ExportError
    count = name not in {"success_ratio", "latency_seconds"}
    return Sample(name, tuple(sorted(labels.items())),
                  _number(value, count=count, ratio=name == "success_ratio"))


def snapshot_from_report(report):
    """Берёт только разрешённые агрегаты; остальные поля отчёта даже не сериализуются."""
    try:
        if report["period"] != "today" or report["timezone"] != TIMEZONE:
            raise ExportError
        day_text = report["start_date"]
        day = date.fromisoformat(day_text)
        if day.isoformat() != day_text or report["end_date"] != day_text:
            raise ExportError
        total = report["totals"]
        samples = []
        for field in ("requests", "successful_requests", "provider_attempts"):
            samples.append(_sample(field, total[field]))
        if total["successful_requests"] > total["requests"]:
            raise ExportError
        if total["success_rate"] is not None:
            samples.append(_sample("success_ratio", total["success_rate"]))
        for field, quantile in (("latency_p50_ms", "0.5"), ("latency_p95_ms", "0.95")):
            if total[field] is not None:
                samples.append(_sample("latency_seconds", _number(total[field]) / 1000, quantile=quantile))
        for code in ("429", "503"):
            samples.append(_sample("http_responses", total["http_" + code], code=code))
        for kind in ("input", "output", "thought", "total"):
            if total[kind + "_tokens"] is not None:
                samples.append(_sample("token_count", total[kind + "_tokens"], type=kind))
        for row in report["by_operation"]:
            operation, mode, provider = row["operation"], row["mode"], row["provider"]
            # Даже пустая группа обязана иметь допустимые категории.
            _sample("operations", 0, operation=operation, mode=mode, provider=provider, outcome="success")
            for outcome, count in row["outcomes"].items():
                samples.append(_sample("operations", count, operation=operation, mode=mode,
                                       provider=provider, outcome=outcome))
        for action in ACTIONS:
            samples.append(_sample("activity", report["product_activity"][action], action=action))
        return _validated_snapshot(day, samples)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise ExportError from None


def _validated_snapshot(day, samples):
    if len(samples) > 1024:
        raise ExportError
    identities = [(sample.name, sample.labels) for sample in samples]
    if len(set(identities)) != len(identities):
        raise ExportError
    required = {("requests", ()), ("successful_requests", ()), ("provider_attempts", ())}
    required.update(("http_responses", (("code", code),)) for code in ("429", "503"))
    required.update(("activity", (("action", action),)) for action in ACTIONS)
    if not required.issubset(identities):
        raise ExportError
    return Snapshot(day, tuple(sorted(samples, key=lambda sample: (sample.name, sample.labels))))


def encode_snapshot(snapshot):
    return {"ok": True, "day": snapshot.day.isoformat(), "samples": [
        {"name": sample.name, "labels": dict(sample.labels), "value": sample.value}
        for sample in snapshot.samples
    ]}


def decode_snapshot(payload):
    """Второй процесс возвращает только закрытый набор значений, не полный отчёт."""
    try:
        if type(payload) is not dict or set(payload) != {"ok", "day", "samples"} or payload["ok"] is not True:
            raise ExportError
        day = date.fromisoformat(payload["day"])
        if day.isoformat() != payload["day"] or type(payload["samples"]) is not list:
            raise ExportError
        samples = []
        for row in payload["samples"]:
            if type(row) is not dict or set(row) != {"name", "labels", "value"} or type(row["labels"]) is not dict:
                raise ExportError
            samples.append(_sample(row["name"], row["value"], **row["labels"]))
        return _validated_snapshot(day, samples)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise ExportError from None


def read_snapshot():
    """Импорт и подключение живут только внутри ограниченного дочернего процесса."""
    from sqlalchemy import text
    from .database import SessionLocal
    from .operation_report import operation_report
    with SessionLocal() as db:
        if db.get_bind().dialect.name != "postgresql":
            raise ExportError
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        db.execute(text("SET LOCAL lock_timeout = '2000ms'"))
        report = operation_report(db, period="today", timezone_name=TIMEZONE, cleanup=False)
        snapshot = snapshot_from_report(report.model_dump(mode="json"))
    # Выход из Session откатывает транзакцию; commit/prune здесь нет.
    return snapshot


def worker_main():
    logging.disable(logging.CRITICAL)
    try:
        payload = encode_snapshot(read_snapshot())
        output = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        if len(output.encode("utf-8")) > MAX_WORKER_BYTES:
            raise ExportError
    except Exception:
        output = '{"ok": false}'
    print(output)
    return 0


def collect_snapshot(*, command=None, timeout=WORKER_TIMEOUT_SECONDS):
    """subprocess.run останавливает и дожидается только собственного worker по deadline."""
    try:
        completed = subprocess.run(
            command or [sys.executable, "-m", "app.metrics_exporter", "--worker"],
            capture_output=True, text=True, check=False, timeout=timeout)
        if completed.returncode or len(completed.stdout.encode("utf-8")) > MAX_WORKER_BYTES:
            raise ExportError
        return decode_snapshot(json.loads(completed.stdout))
    except (subprocess.TimeoutExpired, OSError, UnicodeError, ValueError, TypeError, AttributeError):
        raise ExportError from None


class SnapshotCache:
    """Scrape читает память; сбой БД не обнуляет прежние известные значения."""
    def __init__(self, *, clock=None):
        self._clock = clock or _now
        self._lock = threading.Lock()
        self._snapshot = None
        self._last_success = None
        self._latest_success = False

    def success(self, snapshot):
        now = self._clock()
        with self._lock:
            if snapshot.day != now.astimezone(ZONE).date():
                self._latest_success = False
                return
            self._snapshot = snapshot
            self._last_success = now
            self._latest_success = True

    def failure(self):
        with self._lock:
            self._latest_success = False

    def _view(self):
        now = self._clock()
        with self._lock:
            snapshot = self._snapshot
            last = self._last_success
            latest = self._latest_success
        age = max(0, (now - last).total_seconds()) if last is not None else None
        current = bool(snapshot is not None and snapshot.day == now.astimezone(ZONE).date()
                       and age is not None and age <= MAX_SNAPSHOT_AGE_SECONDS)
        return snapshot, last, age, current, bool(current and latest)

    def is_ready(self):
        return self._view()[-1]

    def render(self):
        snapshot, last, age, current, ready = self._view()
        values = list(snapshot.samples) if current else []
        if last is not None:
            values.extend((
                Sample("last_success_timestamp_seconds", (), last.timestamp()),
                Sample("snapshot_age_seconds", (), age),
            ))
        values.append(Sample("read_success", (), int(ready)))
        lines = []
        for name, description in HELP.items():
            lines.extend(("# HELP " + PREFIX + name + " " + description,
                          "# TYPE " + PREFIX + name + " gauge"))
        for sample in sorted(values, key=lambda row: (row.name, row.labels)):
            # Метки уже проверены по allowlist; произвольных кавычек и переносов здесь нет.
            labels = "{" + ",".join(key + '="' + value + '"' for key, value in sample.labels) + "}" if sample.labels else ""
            lines.append(PREFIX + sample.name + labels + " " + str(sample.value))
        return "\n".join(lines) + "\n"


def make_handler(cache):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            if self.path == "/metrics":
                self._send(200, cache.render().encode("utf-8"), "text/plain; version=0.0.4; charset=utf-8")
            elif self.path == "/health":
                self._send(200, b'{"status":"healthy"}\n', "application/json")
            elif self.path == "/ready":
                ready = cache.is_ready()
                self._send(200 if ready else 503,
                           b'{"status":"ready"}\n' if ready else b'{"status":"not_ready"}\n',
                           "application/json")
            else:
                self._send(404, b'{"status":"not_found"}\n', "application/json")

        def _send(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def log_message(self, _format, *args):
            pass

    return Handler


class ExportServer(HTTPServer):
    allow_reuse_address = True

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address


def sampling_loop(cache, stop, *, collect=None, interval=SAMPLE_INTERVAL_SECONDS):
    collect = collect or collect_snapshot
    while not stop.is_set():
        started = time.monotonic()
        try:
            cache.success(collect())
        except Exception:
            cache.failure()
        stop.wait(max(1, interval - (time.monotonic() - started)))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--worker"]:
        return worker_main()
    if argv:
        print("Неподдерживаемые параметры экспортера.", file=sys.stderr)
        return 2
    cache, stop = SnapshotCache(), threading.Event()
    server = ExportServer(("0.0.0.0", PORT), make_handler(cache))
    server.timeout = 0.5
    def request_stop(_number, _frame):
        stop.set()
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    collector = threading.Thread(target=sampling_loop, args=(cache, stop), daemon=False)
    collector.start()
    try:
        while not stop.is_set():
            server.handle_request()
    finally:
        stop.set()
        server.server_close()
        collector.join(WORKER_TIMEOUT_SECONDS + 2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
