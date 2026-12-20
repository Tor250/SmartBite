"""Синтетический путь DTO → исполнение → закрытая диагностика."""
import json
import logging

import pytest
from sqlalchemy import func, select

from app import main, operation_metrics
from app.models import GenerationDiagnostic, OperationMetric
from app.generation_diagnostics import list_diagnostics
from test_api import auth, register
from test_operation_metrics import vendor, generate


def records(db):
    return db.scalars(select(GenerationDiagnostic).order_by(GenerationDiagnostic.id)).all()


def test_guest_success_stores_original_input_and_public_correlation(api_client, db_session, vendor):
    response = api_client.post("/api/v1/recipes/generate",
        headers={"X-Request-ID": "synthetic-diagnostic-1"},
        json={"products": ["рис", "томат"], "description": "Ужин на двоих"})
    assert response.status_code == 200
    row, = records(db_session)
    assert row.request_id == response.headers["x-request-id"] == "synthetic-diagnostic-1"
    assert row.reason_code == "none" and row.stage == "success"
    detail, = list_diagnostics(db_session, diagnostic_id=row.id, include_input=True)
    assert detail["input"]["description"] == "Ужин на двоих"
    assert detail["input"]["products"] == ["рис", "томат"]
    assert row.user_id is None


def test_private_profile_never_enters_original_request_snapshot(api_client, db_session, vendor):
    account = register(api_client)
    headers = auth(account["access_token"])
    api_client.put("/api/profile", headers=headers, json={"preferences": ["private-profile-taste"],
        "conditions": ["private-health-value"], "medications": ["private-medication"]})
    response = generate(api_client, headers, description="Только текущий запрос")
    assert response.status_code == 200
    row, = records(db_session)
    detail, = list_diagnostics(db_session, diagnostic_id=row.id, include_input=True)
    text = json.dumps(detail["input"], ensure_ascii=False)
    assert "Только текущий запрос" in text
    assert "private-profile" not in text and "private-health" not in text and "private-medication" not in text
    assert "email" not in text and "password" not in text
    assert api_client.delete("/api/account", headers=headers).status_code == 204
    assert not records(db_session)


def test_validation_reason_is_distinct_from_provider_failure(api_client, db_session, vendor):
    assert generate(api_client, exclusions=["рис"]).status_code == 422
    row, = records(db_session)
    assert row.stage == "validation" and row.reason_code == "excluded_ingredient"
    assert "input" not in list_diagnostics(db_session)[0]
    vendor.failures = [429]
    assert generate(api_client).status_code == 503
    row = records(db_session)[-1]
    assert row.stage == "provider" and row.reason_code == "provider_http"
    assert row.provider_http_status == 429


def test_refinement_stores_question_without_model_or_profile_context(api_client, db_session, vendor):
    account = register(api_client)
    headers = auth(account["access_token"])
    recipe = generate(api_client, headers).json()
    response = api_client.post(f"/api/recipes/{recipe['id']}/refine", headers=headers,
        json={"scope": "clarify", "instruction": "Как аккуратно нарезать?"})
    assert response.status_code == 200
    row = records(db_session)[-1]
    detail, = list_diagnostics(db_session, diagnostic_id=row.id, include_input=True)
    assert detail["input"]["instruction"] == "Как аккуратно нарезать?"
    assert "Исходный рецепт" not in json.dumps(detail["input"], ensure_ascii=False)


def test_storage_failure_does_not_change_success_or_metrics(api_client, db_session, vendor, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("private-storage-content")
    monkeypatch.setattr(operation_metrics, "add_diagnostic", broken)
    with caplog.at_level(logging.WARNING):
        assert generate(api_client).status_code == 200
    assert not records(db_session)
    assert db_session.scalar(select(func.count()).select_from(OperationMetric)) == 1
    assert "generation_diagnostic_write_failed" in caplog.text
    assert "private-storage-content" not in caplog.text


def test_unvalidated_body_and_authentication_are_not_captured(api_client, db_session, vendor):
    assert api_client.post("/api/v1/recipes/generate", json={"products_text": "x" * 4001}).status_code == 422
    assert api_client.post("/api/recipes/generate", json={"products": ["рис"]}).status_code == 401
    assert not records(db_session)


def test_terminal_validation_log_has_closed_reason_and_no_raw_input(api_client, db_session, vendor, caplog):
    with caplog.at_level(logging.INFO, logger="smartbite.operation"):
        response = generate(api_client, exclusions=["рис"], description="private-request-text")
    assert response.status_code == 422
    events = [json.loads(row.message) for row in caplog.records if row.name == "smartbite.operation"]
    event, = events
    assert event["outcome"] == "validation_rejected" and event["reason_code"] == "excluded_ingredient"
    assert event["request_id"] == response.headers["x-request-id"]
    assert "private-request-text" not in json.dumps(event)


def test_successful_health_probe_does_not_flood_log(api_client, caplog):
    with caplog.at_level(logging.INFO, logger="smartbite.http"):
        assert api_client.get("/api/health").status_code == 200
    assert not [row for row in caplog.records if row.name == "smartbite.http"]
