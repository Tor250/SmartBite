"""Синтетический ответ Gemini → закрытая причина → API и запись диагностики."""
import copy
import json
import logging

import pytest
from sqlalchemy import func, select

from app import main
from app.gemini_adapter import GeminiRecipeJsonClient, MAX_PROVIDER_RESPONSE_BYTES, REQUEST_TIMEOUT_SECONDS
from app.generator import RecipeGenerationError, RecipeRefusedError, StructuredRecipeGenerator, _failure_details
from app.generation_diagnostics import REASONS, list_diagnostics
from app.models import GenerationDiagnostic, OperationMetric, Recipe
from app.provider_response import PROVIDER_RESPONSE_REASONS, ProviderResponseError
from test_generator import valid_recipe_payload
from test_operation_metrics import generate


def envelope(text=None, finish="STOP"):
    return {"candidates": [{"finishReason": finish, "content": {"parts": [
        {"text": json.dumps(valid_recipe_payload(), ensure_ascii=False) if text is None else text},
    ]}}], "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 7, "totalTokenCount": 18}}


class Opener:
    def __init__(self, value):
        self.value = copy.deepcopy(value)
        self.calls = []
        self.closed = 0

    def __call__(self, request, timeout):
        assert 0 < timeout <= REQUEST_TIMEOUT_SECONDS
        assert json.loads(request.data)["generationConfig"]["maxOutputTokens"] == 2048
        self.calls.append(request)
        owner = self

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                owner.closed += 1

            def read(self, limit):
                assert limit == MAX_PROVIDER_RESPONSE_BYTES + 1
                return json.dumps(owner.value, ensure_ascii=False).encode()

        return Response()


def generator(payload):
    opener = Opener(payload)
    return StructuredRecipeGenerator(GeminiRecipeJsonClient("synthetic-key", "synthetic-model", opener)), opener


FAILURES = [
    (envelope(finish="MAX_TOKENS"), "output_truncated"),
    (envelope(finish="CONTINUATION"), "output_truncated"),
    (envelope(finish="SAFETY"), "provider_blocked"),
    (envelope(finish="SPII"), "provider_blocked"),
    (envelope(finish="RECITATION"), "provider_blocked"),
    (envelope(finish="PRIVATE_UNKNOWN_STATUS"), "provider_status_unknown"),
    ({"promptFeedback": {"blockReason": "SAFETY", "blockReasonMessage": "PRIVATE_PROVIDER_MESSAGE"}}, "provider_blocked"),
    ({"promptFeedback": {"blockReason": "PRIVATE_UNKNOWN_PROMPT_STATUS"}}, "provider_status_unknown"),
    ({"promptFeedback": []}, "provider_invalid_envelope"),
    ({"promptFeedback": {"blockReason": 123}}, "provider_invalid_envelope"),
    ({}, "provider_no_candidate"),
    ({"candidates": []}, "provider_no_candidate"),
    ({"candidates": "PRIVATE_CANDIDATES"}, "provider_no_candidate"),
    ({"candidates": [None]}, "provider_invalid_envelope"),
    ({"candidates": [{"finishReason": 123}]}, "provider_invalid_envelope"),
    ({"candidates": [{"content": []}]}, "provider_invalid_envelope"),
    ({"candidates": [{"content": {"parts": {}}}]}, "provider_invalid_envelope"),
    ({"candidates": [{"content": {"parts": [None]}}]}, "provider_invalid_envelope"),
    ({"candidates": [{"content": {"parts": [{"text": 123}]}}]}, "provider_invalid_envelope"),
    ({"candidates": [{"content": {"parts": [{"thought": "true", "text": "PRIVATE_THOUGHT"}]}}]}, "provider_invalid_envelope"),
    ({"candidates": [{"content": {"parts": [{"thought": True, "text": "PRIVATE_THOUGHT"}]}}]}, "provider_empty_text"),
    ({"candidates": [{"content": {"parts": []}}]}, "provider_empty_text"),
    (envelope(text=" \n\t "), "provider_empty_text"),
    ([], "provider_invalid_envelope"),
    (None, "provider_invalid_envelope"),
]


@pytest.mark.parametrize("payload,reason", FAILURES)
def test_provider_failure_has_closed_reason_and_bounded_attempts_without_response_log(payload, reason, caplog):
    service, opener = generator(payload)
    with caplog.at_level(logging.INFO, logger="smartbite.generator"):
        with pytest.raises(RecipeGenerationError) as caught:
            service.generate("from_products", ["рис", "томат"], [], "PRIVATE_REQUEST")
    assert _failure_details(caught.value) == {"failure_kind": "invalid_response", "provider_reason": reason}
    attempts = 2 if reason == "output_truncated" else 1
    assert len(opener.calls) == opener.closed == attempts
    assert reason in PROVIDER_RESPONSE_REASONS and reason in REASONS
    events = [json.loads(row.message) for row in caplog.records if row.name == "smartbite.generator"]
    assert len(events) == attempts
    for retry in events[:-1]:
        assert retry["event"] == "gemini_response_retry"
        assert retry["provider_reason"] == "output_truncated" and retry["attempt"] == 2
    event = events[-1]
    assert event["result"] == "failed" and event["provider_reason"] == reason
    assert "PRIVATE_" not in caplog.text and "synthetic-key" not in caplog.text
    assert "PRIVATE_" not in str(caught.value)


@pytest.mark.parametrize("finish", [None, "", "FINISH_REASON_UNSPECIFIED", "STOP"])
def test_complete_response_and_legacy_absent_finish_remain_compatible(finish):
    value = envelope(finish=finish)
    raw = value["candidates"][0]["content"]["parts"][0]["text"]
    value["candidates"][0]["content"]["parts"] = [
        {"thought": True, "text": "PRIVATE_THOUGHT_NOT_RECIPE"},
        {"text": raw[:15]}, {"text": raw[15:]},
    ]
    value["promptFeedback"] = {"blockReason": "BLOCK_REASON_UNSPECIFIED"}
    service, opener = generator(value)
    recipe = service.generate("from_products", ["рис", "томат"], [], None)
    assert recipe.title == "Рис с томатами" and len(recipe.ingredients) == 2
    assert len(opener.calls) == opener.closed == 1


def test_reason_allowlist_cannot_be_bypassed_by_exception_mutation():
    error = ProviderResponseError("PRIVATE_REASON")
    assert error.reason_code == "provider_invalid_envelope"
    for changed in ["PRIVATE_REASON", [], None]:
        error.reason_code = changed
        assert _failure_details(error) == {"failure_kind": "invalid_response", "provider_reason": "provider_invalid_envelope"}
        assert "PRIVATE_" not in str(error)


def test_recipe_refusal_is_distinct_from_provider_finish_failure():
    service, opener = generator(envelope(text=json.dumps({"status": "rejected"})))
    with pytest.raises(RecipeRefusedError):
        service.generate("from_products", ["рис"], [], None)
    assert len(opener.calls) == 1


@pytest.mark.parametrize("payload,reason", [FAILURES[i] for i in [0, 2, 5, 6, 10, 13, 21]])
def test_api_keeps_one_metric_and_persists_precise_reason_without_response(
    payload, reason, api_client, db_session, monkeypatch, caplog,
):
    service, opener = generator(payload)
    monkeypatch.setattr(main, "generator", service)
    with caplog.at_level(logging.INFO):
        response = generate(api_client, description="PRIVATE_REQUEST")
    assert response.status_code == 503
    assert "PRIVATE_" not in response.text and "synthetic-key" not in response.text
    diagnostic, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert diagnostic.outcome == "invalid_response" and diagnostic.stage == "provider"
    assert diagnostic.reason_code == reason and diagnostic.provider_http_status is None
    assert diagnostic.request_id == response.headers["x-request-id"]
    details, = list_diagnostics(db_session, diagnostic_id=diagnostic.id)
    assert details["reason_code"] == reason and "input" not in details
    metric, = db_session.scalars(select(OperationMetric)).all()
    attempts = 2 if reason == "output_truncated" else 1
    assert metric.outcome == "invalid_response" and metric.calls == 1
    assert metric.attempts == metric.finished_attempts == attempts
    has_usage = isinstance(payload, dict) and isinstance(payload.get("usageMetadata"), dict)
    assert metric.input_tokens == (11 * attempts if has_usage else None)
    assert metric.output_tokens == (7 * attempts if has_usage else None)
    assert metric.input_token_calls == metric.output_token_calls == int(has_usage)
    assert len(opener.calls) == opener.closed == attempts
    assert db_session.scalar(select(func.count()).select_from(Recipe)) == 0
    assert "PRIVATE_" not in caplog.text and "synthetic-key" not in caplog.text
    events = [json.loads(row.message) for row in caplog.records if row.name == "smartbite.operation"]
    event, = events
    assert event["reason_code"] == reason and event["stage"] == "provider"


def test_json_error_and_mandatory_food_checks_remain_distinct(api_client, db_session, monkeypatch):
    service, _ = generator(envelope(text="not JSON"))
    monkeypatch.setattr(main, "generator", service)
    assert generate(api_client).status_code == 503
    first, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert first.reason_code == "invalid_json"
    service, _ = generator(envelope())
    monkeypatch.setattr(main, "generator", service)
    assert generate(api_client, exclusions=["рис"]).status_code == 422
    last = db_session.scalars(select(GenerationDiagnostic).order_by(GenerationDiagnostic.id.desc())).first()
    assert last.stage == "validation" and last.reason_code == "excluded_ingredient"


def test_finished_recipe_does_not_bypass_missing_ingredient_validation(api_client, db_session, monkeypatch):
    value = valid_recipe_payload()
    value["title"] = "Рис с курицей"
    value["steps"][0]["instruction"] = "Добавьте курицу."
    service, _ = generator(envelope(text=json.dumps(value, ensure_ascii=False)))
    monkeypatch.setattr(main, "generator", service)
    assert generate(api_client).status_code == 422
    row, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert row.stage == "validation" and row.reason_code == "ingredient_consistency"
