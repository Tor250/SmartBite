"""Проверки ограниченного повтора Gemini на поддельных сетевых ответах."""
import json
from io import BytesIO
from urllib.error import HTTPError

import pytest
from app import gemini_adapter
from app.gemini_adapter import GeminiRecipeJsonClient, REQUEST_TIMEOUT_SECONDS


class Response:
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, limit):
        return json.dumps({"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}).encode()


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    sleeps = []
    monkeypatch.setattr(gemini_adapter.time, "monotonic", lambda: now[0])
    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay
    monkeypatch.setattr(gemini_adapter.time, "sleep", sleep)
    monkeypatch.setattr(gemini_adapter.random, "uniform", lambda *args: 1.0)
    return now, sleeps


def http_error(code, headers=None):
    return HTTPError("https://private.example/?key=private-key", code, "private-error", headers or {}, BytesIO(b"private-body"))


def test_503_then_success_reuses_request_and_remaining_budget(clock, caplog):
    now, sleeps = clock
    requests = []
    def open_request(request, timeout):
        requests.append((request, timeout))
        if len(requests) == 1:
            now[0] += 4
            raise http_error(503)
        return Response()
    client = GeminiRecipeJsonClient("private-key", "model", open_request)
    with caplog.at_level("INFO", logger="smartbite.generator"):
        assert client.request_json("private-prompt", "{}") == "{}"
    assert len(requests) == 2
    assert requests[0][0] is requests[1][0]
    assert requests[0][1] == REQUEST_TIMEOUT_SECONDS
    assert requests[1][1] == REQUEST_TIMEOUT_SECONDS - 5
    assert sleeps == [1.0]
    assert "private-" not in caplog.text
    event = json.loads(caplog.records[-1].message)
    assert event["event"] == "gemini_request_retry"
    assert event["attempt"] == 2


def test_repeated_503_stops_after_two_requests(clock):
    calls = []
    def fail(*args, **kwargs):
        calls.append(True)
        raise http_error(503)
    with pytest.raises(RuntimeError):
        GeminiRecipeJsonClient("key", "model", fail).request_json("instruction", "{}")
    assert len(calls) == 2
    assert clock[1] == [1.0]


@pytest.mark.parametrize("code", [400, 401, 403, 404, 429, 500, 502, 504])
def test_other_http_errors_are_not_retried(code, clock):
    calls = []
    def fail(*args, **kwargs):
        calls.append(True)
        raise http_error(code)
    with pytest.raises(RuntimeError):
        GeminiRecipeJsonClient("key", "model", fail).request_json("instruction", "{}")
    assert len(calls) == 1
    assert clock[1] == []


@pytest.mark.parametrize("failure", [TimeoutError("private-error"), OSError("private-error")])
def test_network_failures_are_not_replayed(failure, clock):
    calls = []
    def fail(*args, **kwargs):
        calls.append(True)
        raise failure
    with pytest.raises(RuntimeError):
        GeminiRecipeJsonClient("key", "model", fail).request_json("instruction", "{}")
    assert len(calls) == 1
    assert clock[1] == []


def test_slow_first_attempt_leaves_no_budget_for_retry(clock):
    now, sleeps = clock
    calls = []
    def fail(*args, **kwargs):
        calls.append(True)
        now[0] += REQUEST_TIMEOUT_SECONDS
        raise http_error(503)
    with pytest.raises(RuntimeError):
        GeminiRecipeJsonClient("key", "model", fail).request_json("instruction", "{}")
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("retry_after", ["30", "not-a-date", "Fri, 18 Dec 2026 18:00:00 GMT"])
def test_retry_after_outside_budget_or_unparsed_is_not_ignored(retry_after, clock):
    calls = []
    def fail(*args, **kwargs):
        calls.append(True)
        raise http_error(503, {"Retry-After": retry_after})
    with pytest.raises(RuntimeError):
        GeminiRecipeJsonClient("key", "model", fail).request_json("instruction", "{}")
    assert len(calls) == 1
    assert clock[1] == []


def test_small_retry_after_is_honored(clock):
    calls = []
    def opener(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1: raise http_error(503, {"Retry-After": "3"})
        return Response()
    assert GeminiRecipeJsonClient("key", "model", opener).request_json("instruction", "{}") == "{}"
    assert clock[1] == [3]
