"""Повтор повреждённого ответа: общий бюджет, проверки и учёт без реальной сети."""

import copy
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from sqlalchemy import func, select

from app import gemini_adapter, main, operation_metrics as metrics
from app.gemini_adapter import GeminiRecipeJsonClient, MAX_PROVIDER_RESPONSE_BYTES, REQUEST_TIMEOUT_SECONDS
from app.generator import RecipeGenerationError, RecipeRefusedError, StructuredRecipeGenerator, _failure_details
from app.models import GenerationDiagnostic, OperationMetric, Recipe
from app.operation_report import summarize
from test_api import auth, register
from test_generator import valid_recipe_payload
from test_operation_metrics import generate


USAGE = {"promptTokenCount": 11, "candidatesTokenCount": 7, "thoughtsTokenCount": 3, "totalTokenCount": 21}


def envelope(text=None, *, finish="STOP", usage=USAGE):
    value = {
        "candidates": [{"finishReason": finish, "content": {"parts": [{
            "text": json.dumps(valid_recipe_payload(), ensure_ascii=False) if text is None else text,
        }]}}],
    }
    if usage is not None:
        value["usageMetadata"] = copy.deepcopy(usage)
    return value


class Opener:
    def __init__(self, *responses, clock=None, elapsed=()):
        self.responses = list(responses)
        self.calls = []
        self.closed = 0
        self.clock = clock
        self.elapsed = elapsed

    def __call__(self, request, timeout):
        self.calls.append((request, timeout))
        assert self.responses, "Запрошена лишняя HTTP-попытка"
        if self.clock:
            index = len(self.calls) - 1
            self.clock.now += self.elapsed[index] if index < len(self.elapsed) else 0
        payload = self.responses.pop(0)
        if isinstance(payload, Exception):
            raise payload
        owner = self

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                owner.closed += 1

            def read(self, limit):
                assert limit == MAX_PROVIDER_RESPONSE_BYTES + 1
                return payload if isinstance(payload, bytes) else json.dumps(payload).encode()

        return Response()


@pytest.fixture
def clock(monkeypatch):
    value = SimpleNamespace(now=0.0, sleeps=[])

    def sleep(delay):
        value.sleeps.append(delay)
        value.now += delay

    monkeypatch.setattr(gemini_adapter, "time", SimpleNamespace(monotonic=lambda: value.now, sleep=sleep))
    monkeypatch.setattr(gemini_adapter.random, "uniform", lambda *_: 1.0)
    return value


@pytest.fixture
def trace():
    value = metrics.Trace("generate", "from_products", "gemini")
    token = metrics.current_trace.set(value)
    try:
        yield value
    finally:
        metrics.current_trace.reset(token)


def client(opener):
    return GeminiRecipeJsonClient("PRIVATE_KEY", "synthetic-model", opener)


@pytest.mark.parametrize("first", [
    envelope('PRIVATE_PARTIAL{"title":', finish="MAX_TOKENS"),
    envelope('PRIVATE_PARTIAL{"title":', finish="CONTINUATION"),
    envelope('PRIVATE_PARTIAL{"title":'),
])
def test_recovery_keeps_input_schema_limits_and_uses_remaining_deadline(first, clock, caplog):
    first["candidates"][0]["content"]["parts"].insert(0, {"thought": True, "text": "PRIVATE_THOUGHT"})
    opener = Opener(first, envelope(), clock=clock, elapsed=(4, 1))
    original_input = '{"products":["рис","томат"],"preferences":["без молока"]}'
    with caplog.at_level("INFO", logger="smartbite.generator"):
        result = client(opener).request_json("PRIVATE_SYSTEM", original_input)
    assert json.loads(result) == valid_recipe_payload()
    assert len(opener.calls) == opener.closed == 2
    first_request, second_request = (json.loads(row[0].data) for row in opener.calls)
    assert first_request["contents"] == second_request["contents"]
    assert second_request["contents"][0]["parts"][0]["text"] == original_input
    assert first_request["generationConfig"] == second_request["generationConfig"]
    assert second_request["generationConfig"]["maxOutputTokens"] == 2048
    assert second_request["systemInstruction"]["parts"][0]["text"].startswith("PRIVATE_SYSTEM\n\n")
    assert "PRIVATE_PARTIAL" not in opener.calls[1][0].data.decode()
    assert "PRIVATE_THOUGHT" not in opener.calls[1][0].data.decode()
    assert [row[1] for row in opener.calls] == [25, 21]
    assert clock.now == 5 and not clock.sleeps
    event, = [json.loads(row.message) for row in caplog.records if row.name == "smartbite.generator"]
    assert set(event) == {"event", "request_id", "provider_reason", "attempt"}
    assert event["event"] == "gemini_response_retry" and event["attempt"] == 2
    assert event["provider_reason"] in {"output_truncated", "invalid_json"}
    assert "PRIVATE_" not in caplog.text


@pytest.mark.parametrize("first,second,expected", [
    (envelope(finish="MAX_TOKENS"), envelope(finish="MAX_TOKENS"), "output_truncated"),
    (envelope("broken JSON"), envelope("broken JSON"), "invalid_json"),
    (envelope(finish="MAX_TOKENS"), envelope("broken JSON"), "invalid_json"),
    (envelope("broken JSON"), envelope(finish="SAFETY"), "provider_blocked"),
])
def test_second_failure_stops_and_keeps_final_closed_reason(first, second, expected, clock, trace):
    opener = Opener(first, second)
    service = StructuredRecipeGenerator(client(opener))
    with pytest.raises(RecipeGenerationError) as caught:
        service.generate("from_products", ["рис", "томат"], [], None)
    details = _failure_details(caught.value)
    assert details.get("provider_reason", details["failure_kind"]) == expected
    assert len(opener.calls) == opener.closed == 2
    assert trace.calls == 1 and trace.attempts == trace.finished_attempts == 2
    assert trace.input_tokens == 22 and trace.output_tokens == 14
    assert trace.input_token_calls == trace.output_token_calls == 1


@pytest.mark.parametrize("finish", ["SAFETY", "SPII", "RECITATION", "PRIVATE_NEW_STATUS"])
def test_safety_and_unknown_status_never_trigger_recovery(finish, clock):
    opener = Opener(envelope(finish=finish))
    with pytest.raises(RuntimeError):
        client(opener).request_json("instruction", "{}")
    assert len(opener.calls) == opener.closed == 1
    assert not clock.sleeps


@pytest.mark.parametrize("value", [
    envelope(""), {"candidates": []}, {"candidates": [{"content": []}]},
    b"not an API envelope", b"x" * (MAX_PROVIDER_RESPONSE_BYTES + 1),
])
def test_missing_invalid_or_oversized_envelope_is_not_replayed(value, clock):
    opener = Opener(value)
    with pytest.raises(RuntimeError):
        client(opener).request_json("instruction", "{}")
    assert len(opener.calls) == opener.closed == 1


@pytest.mark.parametrize("text,error_type", [
    ('{"status":"rejected"}', RecipeRefusedError),
    ('{"status":"recipe","title":"Рис"}', RecipeGenerationError),
    ('[]', RecipeGenerationError),
])
def test_complete_refusal_or_invalid_recipe_is_not_regenerated(text, error_type, clock):
    opener = Opener(envelope(text))
    with pytest.raises(error_type):
        StructuredRecipeGenerator(client(opener)).generate("from_products", ["рис"], [], None)
    assert len(opener.calls) == opener.closed == 1


@pytest.mark.parametrize("first", [envelope(finish="MAX_TOKENS"), envelope("broken JSON")])
def test_expired_deadline_does_not_start_recovery(first, clock, trace):
    opener = Opener(first, clock=clock, elapsed=(REQUEST_TIMEOUT_SECONDS,))
    with pytest.raises(RuntimeError):
        client(opener).request_json("instruction", "{}")
    assert len(opener.calls) == opener.closed == 1
    assert trace.calls == trace.attempts == 1
    assert not clock.sleeps


@pytest.mark.parametrize("first,reason", [
    (envelope(finish="MAX_TOKENS"), "output_truncated"),
    (envelope("broken JSON"), "invalid_json"),
])
@pytest.mark.parametrize("logging_seconds", [3, 21])
def test_retry_timeout_accounts_for_logging_before_next_http(
    first, reason, logging_seconds, clock, trace, monkeypatch,
):
    def slow_log(_record):
        clock.now += logging_seconds

    monkeypatch.setattr(gemini_adapter.generator_logger, "info", slow_log)
    opener = Opener(first, envelope(), clock=clock, elapsed=(4, 0))
    if logging_seconds == 21:
        with pytest.raises(RuntimeError) as caught:
            client(opener).request_json("instruction", "{}")
        details = _failure_details(caught.value)
        assert details.get("provider_reason", details["failure_kind"]) == reason
        assert len(opener.calls) == opener.closed == trace.attempts == 1
    else:
        assert json.loads(client(opener).request_json("instruction", "{}")) == valid_recipe_payload()
        assert len(opener.calls) == opener.closed == trace.attempts == 2
        assert opener.calls[1][1] == 18
    assert trace.calls == 1


def http_error():
    return HTTPError("https://synthetic.invalid/PRIVATE_URL", 503, "PRIVATE_ERROR", {}, BytesIO(b"PRIVATE_BODY"))


@pytest.mark.parametrize("http_first", [True, False])
def test_transport_and_content_recovery_share_one_two_attempt_budget(http_first, clock, trace):
    error = http_error()
    broken = envelope(finish="MAX_TOKENS")
    opener = Opener(*( (error, broken) if http_first else (broken, error) ), clock=clock, elapsed=(4, 0))
    with pytest.raises(RuntimeError):
        client(opener).request_json("PRIVATE_SYSTEM", "{}")
    assert len(opener.calls) == 2 and opener.closed == 1
    assert trace.calls == 1 and trace.attempts == trace.finished_attempts == 2 and trace.http_503 == 1
    assert trace.input_tokens == 11 and trace.output_tokens == 7
    assert error.fp is None or error.fp.closed
    assert clock.sleeps == ([1] if http_first else [])
    assert opener.calls[1][1] == (20 if http_first else 21)


@pytest.mark.parametrize("first_usage,second_usage,known_input,known_output,inputs,outputs,thoughts,total", [
    (USAGE, USAGE, 1, 1, 22, 14, 6, 42),
    (None, USAGE, 0, 0, 11, 7, 3, 21),
    (USAGE, None, 0, 0, 11, 7, 3, 21),
    (None, None, 0, 0, None, None, None, None),
    ({"promptTokenCount": 0, "candidatesTokenCount": 0}, {"promptTokenCount": 0, "candidatesTokenCount": 0}, 1, 1, 0, 0, None, None),
    ({"promptTokenCount": True, "candidatesTokenCount": 0}, USAGE, 0, 1, 11, 7, 3, 21),
])
def test_usage_is_sum_of_known_attempts_with_completeness_per_logical_call(
    first_usage, second_usage, known_input, known_output, inputs, outputs, thoughts, total, clock, trace,
):
    opener = Opener(envelope(finish="MAX_TOKENS", usage=first_usage), envelope(usage=second_usage))
    client(opener).request_json("instruction", "{}")
    assert trace.calls == 1 and trace.attempts == trace.finished_attempts == 2
    assert trace.input_token_calls == known_input and trace.output_token_calls == known_output
    assert (trace.input_tokens, trace.output_tokens, trace.thought_tokens, trace.total_tokens) == (inputs, outputs, thoughts, total)


def test_invalid_second_envelope_keeps_first_usage_and_marks_missing_attempt(clock, trace):
    opener = Opener(envelope(finish="MAX_TOKENS"), b"not JSON")
    with pytest.raises(RuntimeError):
        client(opener).request_json("instruction", "{}")
    assert trace.input_tokens == 11 and trace.output_tokens == 7
    assert trace.input_token_calls == trace.output_token_calls == 0


def test_for_schema_recovery_preserves_review_schema_and_does_not_mutate_original(clock):
    opener = Opener(envelope("broken"), envelope('{"verdict":"approved"}'))
    original = client(opener)
    schema = {"type": "object", "properties": {"verdict": {"type": "string"}}}
    adapted = original.for_schema(schema)
    assert adapted.request_json("review", "{}") == '{"verdict":"approved"}'
    assert all(json.loads(row[0].data)["generationConfig"]["responseFormat"]["text"]["schema"] == schema for row in opener.calls)
    assert original._response_schema != schema


def test_api_recovery_persists_one_recipe_operation_and_diagnostic(api_client, db_session, monkeypatch):
    account = register(api_client)
    opener = Opener(envelope(finish="MAX_TOKENS"), envelope())
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(client(opener)))
    response = generate(api_client, auth(account["access_token"]))
    assert response.status_code == 200 and response.json()["id"] is not None
    assert db_session.scalar(select(func.count()).select_from(Recipe)) == 1
    metric, = db_session.scalars(select(OperationMetric)).all()
    assert metric.outcome == "success" and metric.recovered_request is True
    assert (metric.calls, metric.attempts, metric.finished_attempts) == (1, 2, 2)
    assert (metric.input_tokens, metric.output_tokens, metric.thought_tokens, metric.total_tokens) == (22, 14, 6, 42)
    totals = summarize([metric], request_latency=True)
    assert totals["requests"] == totals["recovered_requests"] == totals["retries"] == 1
    assert totals["input_token_calls"] == totals["output_token_calls"] == 1
    assert totals["unknown_input_calls"] == totals["unknown_output_calls"] == 0
    diagnostic, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert diagnostic.outcome == "success" and diagnostic.reason_code == "none"
    assert len(opener.calls) == opener.closed == 2


@pytest.mark.parametrize("problem,reason", [
    ("exclusion", "excluded_ingredient"),
    ("inventory", "inventory_mismatch"),
    ("mentioned_product", "ingredient_consistency"),
])
def test_recovered_recipe_still_passes_all_application_checks(problem, reason, api_client, db_session, monkeypatch):
    value = valid_recipe_payload()
    request = {}
    if problem == "exclusion":
        request["exclusions"] = ["рис"]
    elif problem == "inventory":
        value["ingredients"].append({"name": "курица", "quantity": "100 г"})
    else:
        value["title"] = "Рис с курицей"
        value["steps"][0]["instruction"] = "Добавьте курицу."
    opener = Opener(envelope(finish="MAX_TOKENS"), envelope(json.dumps(value)))
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(client(opener)))
    response = generate(api_client, **request)
    assert response.status_code == 422
    assert len(opener.calls) == opener.closed == 2
    assert db_session.scalar(select(func.count()).select_from(Recipe)) == 0
    metric, = db_session.scalars(select(OperationMetric)).all()
    assert metric.outcome == "validation_rejected" and metric.recovered_request is False
    assert metric.calls == 1 and metric.attempts == 2
    diagnostic, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert diagnostic.stage == "validation" and diagnostic.reason_code == reason
