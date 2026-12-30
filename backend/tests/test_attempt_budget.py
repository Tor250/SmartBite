"""Экспериментальный лимит обращений к моделям: без сети и рабочих данных."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select

from app import attempt_budget
from app.attempt_budget import AttemptBudget, AttemptLimit, WINDOW
from app.models import Recipe
from app.qwen_adapter import QwenRecipeJsonClient
from test_api import auth, register
from test_operation_metrics import generate, rows, vendor
from test_refinement_api import anonymous_request
from test_shared_import import transient_payload


@pytest.mark.parametrize("total, account", [
    ("0", ""), ("100001", ""), ("", "4"), ("25", "26"),
    ("20", "0"), ("1.5", ""), ("-3", ""), ("", "oops"),
])
def test_bad_quota_configuration_does_not_silently_disable_it(monkeypatch, total, account):
    monkeypatch.setenv("SMARTBITE_MODEL_ATTEMPTS_24H", total)
    monkeypatch.setenv("SMARTBITE_ACCOUNT_ATTEMPTS_24H", account)
    with pytest.raises(ValueError):
        attempt_budget.configured_budget()


def test_defaults_off_no_account_tracking(monkeypatch):
    monkeypatch.delenv("SMARTBITE_MODEL_ATTEMPTS_24H", raising=False)
    monkeypatch.delenv("SMARTBITE_ACCOUNT_ATTEMPTS_24H", raising=False)
    budget = attempt_budget.configured_budget()
    with budget.scope(12):
        budget.take()
    assert not budget._accounts and not budget._window


def test_later_of_two_reset_times_rounds_up_and_refusal_does_not_spend_quota():
    at = [0.0]
    budget = AttemptBudget(2, 1, clock=lambda: at[0])
    budget.take()
    with budget.scope(1):
        at[0] = 60.25
        budget.take()
        at[0] = WINDOW - 0.1
        with pytest.raises(AttemptLimit) as blocked:
            budget.take()
        assert blocked.value.retry_after == 61
        at[0] = WINDOW
        with budget.scope(None):
            budget.take()
        with pytest.raises(AttemptLimit) as blocked:
            budget.take()
        assert blocked.value.retry_after == 61
        at[0] += 60.25
        budget.take()
    at[0] += WINDOW
    budget.take()
    assert not budget._accounts


def test_parallel_calls_share_ceiling_and_do_not_mix_account_limits():
    budget = AttemptBudget(4, 2)
    barrier = Barrier(8)

    def use(i):
        with budget.scope(i % 2):
            barrier.wait(timeout=5)
            try:
                budget.take()
            except AttemptLimit:
                return None
            return i % 2

    with ThreadPoolExecutor(max_workers=8) as pool:
        result = list(pool.map(use, range(8)))
    assert result.count(0) == result.count(1) == 2
    with pytest.raises(AttemptLimit):
        budget.take()


def test_deletion_detaches_inflight_bucket_but_not_process_spend():
    budget = AttemptBudget(2, 2)
    with budget.scope(31):
        budget.take()
        budget.forget(31)
        budget.take()
    assert not budget._accounts
    assert all(bucket.owner is None for _, bucket in budget._window)
    with pytest.raises(AttemptLimit):
        budget.take()


def test_api_keeps_account_quota_across_calls_and_removes_it_on_deletion(api_client, db_session, vendor, monkeypatch):
    budget = AttemptBudget(10, 1)
    monkeypatch.setattr(attempt_budget, "budget", budget)
    one = register(api_client, "one-budget@example.test")
    two = register(api_client, "two-budget@example.test")
    headers = auth(one["access_token"])
    assert generate(api_client, headers).status_code == 200
    blocked = generate(api_client, headers)
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "MODEL_ATTEMPT_LIMIT"
    assert 1 <= int(blocked.headers["Retry-After"]) <= WINDOW
    assert "через" in blocked.json()["message"]
    assert generate(api_client, auth(two["access_token"])).status_code == 200
    assert generate(api_client).status_code == 200
    denied = rows(db_session)[1]
    assert denied.outcome == "busy"
    assert denied.calls == denied.attempts == denied.http_429 == 0
    assert api_client.delete("/api/account", headers=headers).status_code == 204
    assert set(budget._accounts) == {two["user_id"]}
    assert len(budget._window) == 3


def test_retry_after_503_rechecks_budget_before_another_http_attempt(api_client, db_session, vendor, monkeypatch):
    monkeypatch.setattr(attempt_budget, "budget", AttemptBudget(1))
    vendor.failures = [503, 503]
    result = generate(api_client)
    assert result.status_code == 429
    assert vendor.failures == [503]
    record, = rows(db_session)
    assert record.calls == record.attempts == record.http_503 == 1
    assert record.outcome == "busy" and not record.http_429
    assert api_client.post("/api/v1/recipes/refine", json=anonymous_request()).status_code == 429


def test_review_does_not_save_unchecked_recipe_when_second_attempt_is_denied(
        api_client, db_session, vendor, monkeypatch):
    monkeypatch.setattr(attempt_budget, "budget", AttemptBudget(1))
    account = register(api_client)
    result = generate(api_client, auth(account["access_token"]), ai_review_enabled=True)
    assert result.status_code == 429 and "ingredients" not in result.json()
    assert db_session.scalar(select(func.count()).select_from(Recipe)) == 0
    reported = {row.operation: row for row in rows(db_session)}
    assert reported["generate"].attempts == 1
    assert reported["ai_review"].attempts == 0
    assert all(row.outcome == "busy" and not row.http_429 for row in reported.values())


def test_import_check_uses_same_member_limit(api_client, db_session, vendor, monkeypatch):
    budget = AttemptBudget(10, 1)
    monkeypatch.setattr(attempt_budget, "budget", budget)
    account = register(api_client)
    with budget.scope(account["user_id"]):
        budget.take()
    body = transient_payload()
    body["source"]["ai_review_enabled"] = True
    response = api_client.post("/api/recipes/import", headers=auth(account["access_token"]), json=body)
    assert response.status_code == 429
    assert db_session.scalar(select(func.count()).select_from(Recipe)) == 0


def test_qwen_and_gemini_share_the_process_ceiling(api_client, vendor, monkeypatch):
    monkeypatch.setattr(attempt_budget, "budget", AttemptBudget(1))
    assert generate(api_client).status_code == 200
    qwen = QwenRecipeJsonClient("synthetic", "synthetic",
        opener=lambda *_args, **_kwargs: pytest.fail("После лимита нельзя открывать соединение"))
    with pytest.raises(AttemptLimit):
        qwen.request_json("Проверка", "{}")


def test_input_rejection_spends_no_attempt(api_client, vendor, monkeypatch):
    budget = AttemptBudget(1)
    monkeypatch.setattr(attempt_budget, "budget", budget)
    assert generate(api_client, exclusions=["непонятный-продукт"]).status_code == 422
    assert generate(api_client).status_code == 200


def test_rejection_after_model_response_does_spend_attempt(api_client, db_session, vendor, monkeypatch):
    monkeypatch.setattr(attempt_budget, "budget", AttemptBudget(1))
    assert generate(api_client, exclusions=["рис", "томат"]).status_code == 422
    assert rows(db_session)[0].attempts == 1
    assert generate(api_client).status_code == 429
