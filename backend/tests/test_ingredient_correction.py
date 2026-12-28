"""Исправление пропущенного ингредиента с общими лимитами и без реальной сети."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from threading import Barrier, Event

import pytest
from sqlalchemy import select

from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.application.refinement import RefineRecipeCommand, refine_recipe
from app.generation_runner import GenerationRunner, GenerationTimedOut
from app.generator import (
    RecipeDraft, RecipeGenerationError, RecipeIngredient, RecipeRefusedError, RecipeStep,
    StructuredRecipeGenerator, _failure_details,
)
from app.models import GenerationDiagnostic, OperationMetric, Recipe
from app.operation_metrics import Trace, current_trace
from app.recipe_review import JsonRecipeReviewer
from test_api import auth, register
from test_gemini_response_recovery import Opener, client, clock, envelope, http_error, trace
from test_operation_metrics import generate


def command(**changes):
    return replace(GenerateRecipeCommand(
        "from_products", ["рис", "томат"], None, ["быстро"], ["без орехов"],
        equipment=["Кастрюля"], difficulty_min=1, difficulty_max=3,
    ), **changes)


def recipe(*, names=("рис", "томат"), title="Ужин", step="Сварите рис.", source=None, usage=True):
    value = {
        "status": "recipe", "title": title,
        "ingredients": [{"name": name, "quantity": "100 г"} for name in names],
        "steps": [{"instruction": step, "duration_minutes": 10}],
        "missing_products": ["не доверяем этому списку"],
    }
    if source is not None:
        value["source_products"] = source
    return envelope(json.dumps(value, ensure_ascii=False), **({} if usage else {"usage": None}))


def unpack(request):
    body = json.loads(request.data)
    return (body["systemInstruction"]["parts"][0]["text"],
            json.loads(body["contents"][0]["parts"][0]["text"]), body["generationConfig"])


def service(opener):
    return StructuredRecipeGenerator(client(opener))


@pytest.mark.parametrize("free_text", [False, True])
def test_one_correction_uses_only_names_and_keeps_confirmed_stock_and_constraints(free_text, clock, trace, caplog):
    stock = ["рис", "помидоры"]
    request = command(products=[] if free_text else stock,
                      products_text="PRIVATE_RAW: 100 г рис, помидоры" if free_text else None)
    conflict = recipe(names=["рис"], title="PRIVATE_TITLE с помидорами",
                      step="PRIVATE_INSTRUCTION. Добавьте чеснок.", source=stock)
    opener = Opener(conflict, recipe(source=stock), clock=clock, elapsed=(6, 2))
    with caplog.at_level("INFO", logger="smartbite.generator"):
        result = generate_recipe(request, service(opener))
    assert result.input_products == stock and result.missing_products == []
    assert [i.name for i in result.ingredients] == ["рис", "томат"]
    assert result.title == "Ужин"
    assert [t for _, t in opener.calls] == [25, 19] and opener.closed == 2
    first, original, schema = unpack(opener.calls[0][0])
    fixed, sent, second_schema = unpack(opener.calls[1][0])
    assert second_schema == schema and schema["maxOutputTokens"] == 2048
    assert "предыдущем варианте" not in first
    assert 'убери недоступные продукты: ["чеснок"]' in fixed
    assert 'с количеством: ["томат"]' in fixed
    assert sent == {"products": stock, "description": original["description"], "preferences": ["быстро"]}
    assert "Кастрюля" in sent["description"] and "1–3" in sent["description"]
    assert "миндаль" in sent["description"] and "арахис" in sent["description"]
    assert "PRIVATE_" not in opener.calls[1][0].data.decode() and "PRIVATE_" not in caplog.text
    records = [json.loads(r.message) for r in caplog.records if r.name == "smartbite.generator"]
    retry, = [e for e in records if e["event"] == "gemini_response_retry"]
    assert retry["provider_reason"] == "ingredient_consistency" and retry["attempt"] == 2
    assert set(retry) == {"event", "provider_reason", "attempt", "request_id"}
    assert trace.calls == 1 and trace.attempts == trace.finished_attempts == 2
    assert (trace.input_tokens, trace.output_tokens, trace.total_tokens) == (22, 14, 42)
    assert trace.input_token_calls == trace.output_token_calls == 1


def test_free_choice_recomputes_shopping_list_and_preserves_partial_usage(trace):
    opener = Opener(recipe(names=["рис"], step="Добавьте чеснок.", usage=False),
                    recipe(names=["рис", "чеснок", "вода"], source=["рис"]))
    result = generate_recipe(command(mode="preferences", description="Ужин", products=["рис"]), service(opener))
    assert result.missing_products == ["чеснок"]
    instruction, sent, _ = unpack(opener.calls[1][0])
    assert 'с количеством: ["чеснок"]' in instruction and 'убери недоступные продукты: []' in instruction
    assert sent["products"] == ["рис"] and "Ужин" in sent["description"]
    assert trace.calls == 1 and trace.attempts == 2
    assert trace.total_tokens == 21 and trace.input_token_calls == trace.output_token_calls == 0


@pytest.mark.parametrize("step", ["Промойте рис водой.", "Залейте кипятком."])
def test_plain_water_already_handled_locally_needs_no_retry(step):
    opener = Opener(recipe(step=step))
    result = generate_recipe(command(), service(opener))
    assert len(opener.calls) == 1 and not result.missing_products
    assert ("вода" in [item.name for item in result.ingredients]) == ("кипятком" in step)


@pytest.mark.parametrize("first,reason", [
    (recipe(step="Добавьте чеснок и кешью."), "excluded_ingredient"),
    (recipe(step="Добавьте чеснок.", names=["рис", "орехи"]), "excluded_ingredient"),
    (recipe(step="Добавьте чеснок.", names=["рис", "неизвестный соус"]), "unverified_ingredient"),
    (recipe(step="Добавьте чеснок.", names=["рис", "лук"]), "inventory_mismatch"),
])
def test_conflict_or_unverified_composition_is_not_repaired(first, reason):
    opener = Opener(first)
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(), service(opener))
    assert failure.value.reason_code == reason and len(opener.calls) == 1


@pytest.mark.parametrize("second,reason", [
    (recipe(title="Рис с чесноком"), "ingredient_consistency"),
    (recipe(names=["рис", "лук"]), "inventory_mismatch"),
    (recipe(step="Добавьте миндальное масло."), "excluded_ingredient"),
    (recipe(names=["неизвестный соус"]), "unverified_ingredient"),
    (recipe(source=["рис", "томат", "лук"]), "source_parse_mismatch"),
])
def test_every_check_is_applied_again_and_never_restarts(second, reason):
    opener = Opener(recipe(title="Рис с чесноком"), second)
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(), service(opener))
    assert failure.value.reason_code == reason
    assert len(opener.calls) == opener.closed == 2


@pytest.mark.parametrize("stock", [None, [], ["рис"], ["рис", "томат", "чеснок"]])
def test_free_text_stock_cannot_be_reinterpreted_by_second_attempt(stock):
    # Даже третье слово исходного текста не должно стать новым запасом при исправлении.
    opener = Opener(recipe(title="Рис с чесноком", source=["рис", "томат"]), recipe(source=stock))
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(products=[], products_text="рис, томат, чеснок"), service(opener))
    assert failure.value.reason_code == "source_parse_mismatch" and len(opener.calls) == 2


def test_bad_initial_parse_never_uses_spare_attempt():
    opener = Opener(recipe(title="Рис с чесноком", source=["рис", "томат"]))
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(products=[], products_text="рис"), service(opener))
    assert failure.value.reason_code == "source_parse_mismatch" and len(opener.calls) == 1


@pytest.mark.parametrize("first", [envelope("broken"), envelope(finish="MAX_TOKENS"), http_error()])
def test_first_recovery_already_used_the_second_attempt(first, clock, trace):
    opener = Opener(first, recipe(title="Рис с чесноком"))
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(), service(opener))
    assert failure.value.reason_code == "ingredient_consistency"
    assert len(opener.calls) == trace.attempts == 2 and trace.calls == 1


@pytest.mark.parametrize("last,reason", [
    (envelope("broken"), "invalid_json"), (envelope(finish="MAX_TOKENS"), "output_truncated"),
    (envelope(finish="SAFETY"), "provider_blocked"), (http_error(), "provider_http"),
    (TimeoutError(), "timeout"),
])
def test_transport_recovery_cannot_follow_ingredient_correction(last, reason, clock, trace):
    opener = Opener(recipe(title="Рис с чесноком"), last)
    with pytest.raises(RecipeGenerationError) as failure:
        generate_recipe(command(), service(opener))
    details = _failure_details(failure.value)
    assert details.get("provider_reason", details["failure_kind"]) == reason
    assert trace.attempts == len(opener.calls) == 2 and trace.calls == 1 and not clock.sleeps


@pytest.mark.parametrize("second", [False, True])
def test_valid_refusal_has_no_retry(second):
    responses = [recipe(title="Рис с чесноком")] if second else []
    responses.append(envelope('{"status":"rejected"}'))
    opener = Opener(*responses)
    with pytest.raises(RecipeRefusedError):
        generate_recipe(command(), service(opener))
    assert len(opener.calls) == len(responses)


def test_missing_ingredient_after_deadline_does_not_spend_another_request(clock, trace):
    opener = Opener(recipe(title="Рис с чесноком"), clock=clock, elapsed=(25,))
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(), service(opener))
    assert failure.value.reason_code == "ingredient_consistency"
    assert trace.attempts == len(opener.calls) == 1


def test_clarify_cannot_change_composition_on_correction():
    source = RecipeDraft("Рис", [RecipeIngredient("рис", "100 г")], 10, [RecipeStep("Сварите рис.")], [])
    request = RefineRecipeCommand(source, command(), "clarify", "Объясни подробнее")
    opener = Opener(recipe(names=["рис"], title="Рис с томатами"), recipe())
    with pytest.raises(RecipeRequestError, match="изменился состав"):
        refine_recipe(request, service(opener))
    assert len(opener.calls) == 2 and len(source.ingredients) == 1
    _, sent, _ = unpack(opener.calls[1][0])
    assert "Объясни подробнее" in sent["description"] and "Сохрани состав" in sent["description"]


@pytest.mark.parametrize("verdict,status", [("approved", 200), ("rejected", 422), ("uncertain", 422)])
def test_only_final_candidate_reaches_review_and_storage(api_client, db_session, monkeypatch, verdict, status):
    credentials = auth(register(api_client)["access_token"])
    opener = Opener(recipe(title="PRIVATE_DRAFT с чесноком"), recipe(),
                    envelope(json.dumps({"verdict": verdict, "message": "Синтетическая проверка"})))
    generator = service(opener)
    monkeypatch.setattr(main, "generator", generator)
    monkeypatch.setattr(main, "reviewer", JsonRecipeReviewer(generator.client))
    response = generate(api_client, credentials, ai_review_enabled=True)
    assert response.status_code == status and len(opener.calls) == 3
    assert "PRIVATE_DRAFT" not in response.text
    _, review, _ = unpack(opener.calls[2][0])
    assert review["recipe"]["title"] == "Ужин"
    saved = db_session.scalars(select(Recipe)).all()
    assert [r.title for r in saved] == (["Ужин"] if status == 200 else [])
    metrics = db_session.scalars(select(OperationMetric).order_by(OperationMetric.id)).all()
    assert [(r.operation, r.calls, r.attempts) for r in metrics] == [("generate", 1, 2), ("ai_review", 1, 1)]
    assert metrics[0].recovered_request == (status == 200)
    diagnostic, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert diagnostic.reason_code == ("none" if status == 200 else "review_rejected")


@pytest.mark.parametrize("signed_in", [False, True])
def test_two_bad_results_end_with_one_explanation_and_diagnostic(api_client, db_session, monkeypatch, signed_in):
    headers = auth(register(api_client)["access_token"]) if signed_in else {}
    opener = Opener(recipe(title="Рис с чесноком"), recipe(title="PRIVATE_DRAFT с луком"))
    monkeypatch.setattr(main, "generator", service(opener))
    response = generate(api_client, headers)
    assert response.status_code == 422 and len(opener.calls) == 2
    body = response.json()
    message = body.get("detail") or body["message"]
    assert "«лук»" in message and "список" in message and "PRIVATE_DRAFT" not in response.text
    assert "чеснок" not in message and "ingredients" not in body
    assert db_session.scalar(select(Recipe)) is None
    metric, = db_session.scalars(select(OperationMetric)).all()
    assert (metric.calls, metric.attempts, metric.finished_attempts) == (1, 2, 2)
    assert not metric.recovered_request
    diagnostic, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert diagnostic.stage == "validation" and diagnostic.reason_code == "ingredient_consistency"


@pytest.mark.parametrize("cancel", [True, False])
@pytest.mark.parametrize("first", [recipe(title="Рис с чесноком"), envelope("broken"), http_error()])
def test_late_worker_never_opens_a_retry_after_timeout_or_cancellation(cancel, first):
    pending, release = Event(), Event()
    opener = Opener(first, recipe())

    def blocked(request, timeout):
        pending.set()
        assert release.wait(5)
        return opener(request, timeout)

    runner = GenerationRunner(max_concurrent=1, timeout_seconds=2 if cancel else 0.15)

    async def scenario():
        task = asyncio.create_task(runner.run(generate_recipe, command(), service(blocked)))
        for _ in range(100):
            if pending.is_set():
                break
            await asyncio.sleep(0.005)
        assert pending.is_set()
        if cancel:
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else GenerationTimedOut):
            await task

    try:
        asyncio.run(scenario())
    finally:
        release.set()
        runner.shutdown()
    assert len(opener.calls) == 1
    assert 0 < opener.calls[0][1] <= (2 if cancel else 0.15)


def test_same_adapter_does_not_share_retry_hint_or_budget_across_users():
    both = Barrier(2, timeout=4)
    scenarios = {
        "A": (Opener(recipe(title="Рис с чесноком"), recipe(title="Ужин A")), "чеснок"),
        "B": (Opener(recipe(title="Рис с луком"), recipe(title="Ужин B")), "лук"),
    }

    def parallel(request, timeout):
        instruction, payload, _ = unpack(request)
        role, = payload["preferences"]
        opener, missing = scenarios[role]
        if not opener.calls:
            both.wait()
        else:
            assert f'убери недоступные продукты: ["{missing}"]' in instruction
        return opener(request, timeout)

    generator = service(parallel)

    def run(role):
        local = Trace("generate", "from_products", "gemini")
        token = current_trace.set(local)
        try:
            result = generate_recipe(command(preferences=[role]), generator)
            return result.title, local.calls, local.attempts, local.total_tokens
        finally:
            current_trace.reset(token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, scenarios))
    assert results == [("Ужин A", 1, 2, 42), ("Ужин B", 1, 2, 42)]
    assert all(len(opener.calls) == 2 for opener, _ in scenarios.values())


def test_unbounded_adapter_has_no_implicit_extra_call():
    class External:
        calls = 0

        def request_json(self, *_):
            self.calls += 1
            return recipe(title="Рис с чесноком")["candidates"][0]["content"]["parts"][0]["text"]

    adapter = External()
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(), StructuredRecipeGenerator(adapter))
    assert failure.value.reason_code == "ingredient_consistency" and adapter.calls == 1


def test_late_second_reply_never_becomes_a_recipe(clock, trace):
    opener = Opener(recipe(title="Рис с чесноком"), recipe(), clock=clock, elapsed=(15, 11))
    with pytest.raises(RecipeGenerationError) as failure:
        generate_recipe(command(), service(opener))
    assert _failure_details(failure.value)["failure_kind"] == "timeout"
    assert [timeout for _, timeout in opener.calls] == [25, 10]
    assert trace.attempts == trace.finished_attempts == 2 and trace.calls == 1


def test_repeated_gap_in_an_allowed_product_does_not_blame_user_inventory(api_client, monkeypatch):
    draft = recipe(names=["рис"], step="Добавьте помидоры.")
    opener = Opener(draft, draft)
    monkeypatch.setattr(main, "generator", service(opener))
    response = generate(api_client)
    assert response.status_code == 422 and len(opener.calls) == 2
    assert "«томат»" in response.json()["message"]
    assert "уточните свой список" not in response.json()["message"]
    assert response.json()["code"] == "RECIPE_REJECTED"
