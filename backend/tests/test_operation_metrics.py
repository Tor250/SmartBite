"""Проверки метрик: модель, повторы, отказы, согласие, периоды и конкуренция."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import json
from threading import Barrier, Event
from urllib.error import HTTPError, URLError

import httpx
import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import SQLAlchemyError
from app import main, gemini_adapter, operation_metrics as metrics
from app.generator import StructuredRecipeGenerator
from app.gemini_adapter import GeminiRecipeJsonClient
from app.generation_runner import GenerationRunner, GenerationBusy, GenerationTimedOut
from app.models import OperationMetric, User, utc_now
from app.operation_report import operation_report, report_period, summarize
from app.recipe_review import JsonRecipeReviewer
from app.observability import request_id_context
from test_api import auth, register
from test_generator import valid_recipe_payload


class Response:
    def __init__(self, value): self.value = value
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def read(self, _): return json.dumps(self.value).encode()


class Vendor:
    def __init__(self):
        self.failures = []
        self.refuse = False
        self.review = "approved"
    def __call__(self, request, timeout):
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, BaseException): raise failure
            if failure:
                raise HTTPError("https://synthetic.invalid/?key=private", failure, "private-error", {}, BytesIO(b"private"))
        body = json.loads(request.data)
        properties = body["generationConfig"]["responseFormat"]["text"]["schema"]["properties"]
        output = {"verdict": self.review, "message": "Синтетическая проверка"} if "verdict" in properties else valid_recipe_payload()
        if self.refuse and "status" in properties:
            output = {"status": "rejected"}
        return Response({"candidates": [{"content": {"parts": [{"text": json.dumps(output)}]}}],
                         "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 7,
                                           "thoughtsTokenCount": 3, "totalTokenCount": 21}})


@pytest.fixture
def vendor(monkeypatch):
    vendor = Vendor()
    client = GeminiRecipeJsonClient("synthetic-key", "synthetic-model", vendor)
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(client))
    monkeypatch.setattr(main, "reviewer", JsonRecipeReviewer(client))
    monkeypatch.setattr(gemini_adapter.random, "uniform", lambda *_: 0)
    return vendor


def generate(client, headers=None, **extra):
    return client.post("/api/recipes/generate" if headers else "/api/v1/recipes/generate",
                       headers=headers or {}, json={"mode": "from_products", "products": ["рис", "томат"], **extra})


def rows(db):
    return db.scalars(select(OperationMetric).order_by(OperationMetric.id)).all()


def test_retry_is_one_request_two_attempts_and_usage_is_not_doubled(api_client, db_session, vendor, monkeypatch):
    vendor.failures = [503]
    assert generate(api_client).status_code == 200
    record, = rows(db_session)
    assert (record.operation, record.provider, record.outcome) == ("generate", "gemini", "success")
    assert (record.calls, record.attempts, record.finished_attempts, record.http_503) == (1, 2, 2, 1)
    assert record.recovered_request is True
    assert (record.input_tokens, record.output_tokens, record.total_tokens) == (11, 7, 21)
    assert record.input_token_calls == record.output_token_calls == 1
    account = register(api_client)
    monkeypatch.setenv("SMARTBITE_ADMIN_EMAILS", account["email"])
    response = api_client.get("/api/admin/operations?period=today&timezone=UTC", headers=auth(account["access_token"]))
    assert response.status_code == 200
    totals = response.json()["totals"]
    assert totals["requests"] == 1 and totals["provider_attempts"] == 2 and totals["retries"] == 1
    assert totals["recovered_requests"] == 1 and totals["input_tokens"] == 11
    assert totals["unknown_input_calls"] == 0 and totals["estimated_cost"] is None
    assert "private" not in response.text and account["email"] not in response.text


@pytest.mark.parametrize("failures,expected,http429,http503", [
    ([429], "provider_http", 1, 0), ([503, 503], "provider_http", 0, 2),
    ([URLError("private")], "network", 0, 0), ([TimeoutError("private")], "timeout", 0, 0),
])
def test_failures_have_separate_categories_and_unknown_usage(api_client, db_session, vendor, failures, expected, http429, http503):
    vendor.failures = failures
    assert generate(api_client).status_code == 503
    record, = rows(db_session)
    assert record.outcome == expected and record.http_429 == http429 and record.http_503 == http503
    assert record.input_tokens is None and record.output_tokens is None
    summary = summarize([record], request_latency=True)
    assert summary["success_rate"] == 0 and summary["unknown_input_calls"] == 1
    assert summary["recovered_requests"] == 0


def test_refusal_and_server_validation_are_different(api_client, db_session, vendor):
    vendor.refuse = True
    assert generate(api_client).status_code == 422
    vendor.refuse = False
    assert generate(api_client, exclusions=["рис"]).status_code == 422
    assert [row.outcome for row in rows(db_session)] == ["refused", "validation_rejected"]


@pytest.mark.parametrize("verdict,status", [("approved", 200), ("rejected", 422), ("uncertain", 422)])
def test_ai_review_is_separate_and_parent_counts_only_one_request(api_client, db_session, vendor, verdict, status):
    vendor.review = verdict
    assert generate(api_client, ai_review_enabled=True).status_code == status
    values = rows(db_session)
    assert [row.operation for row in values] == ["generate", "ai_review"]
    assert [row.calls for row in values] == [1, 1]
    totals = summarize(values, request_latency=True)
    assert totals["requests"] == 1 and totals["operations"] == 2 and totals["provider_calls"] == 2
    assert totals["successful_requests"] == int(status == 200)
    assert totals["input_tokens"] == 22


def test_refinement_scopes_and_history_optout_are_measured(api_client, db_session, vendor):
    account = register(api_client)
    headers = auth(account["access_token"])
    recipe = generate(api_client, headers).json()
    for scope in ("clarify", "adjust", "replace"):
        response = api_client.post(f"/api/recipes/{recipe['id']}/refine", headers=headers,
                                   json={"scope": scope, "instruction": "Понятнее"})
        assert response.status_code == 200
    api_client.put("/api/profile", headers=headers, json={"save_history": False})
    assert generate(api_client, headers).json()["id"] is None
    assert [row.operation for row in rows(db_session)] == ["generate", "clarify", "adjust", "replace", "generate"]


def test_legacy_statistics_flag_never_purges_or_disables_metrics(api_client, db_session, vendor):
    account = register(api_client)
    headers = auth(account["access_token"])
    db_session.get(User, account["user_id"]).profile.collect_statistics = False
    db_session.commit()
    assert generate(api_client, headers).status_code == 200
    assert len(rows(db_session)) == 1
    response = api_client.put("/api/profile", headers=headers, json={"collect_statistics": False})
    assert response.status_code == 200 and "collect_statistics" not in response.json()
    assert len(rows(db_session)) == 1
    assert generate(api_client, headers).status_code == 200
    assert api_client.post("/api/v1/recipes/generate", headers=headers, json={"products": ["рис", "томат"]}).status_code == 200
    assert len(rows(db_session)) == 3
    api_client.put("/api/profile", headers=headers, json={"collect_statistics": True})
    assert len(rows(db_session)) == 3
    assert generate(api_client, headers).status_code == 200
    assert len(rows(db_session)) == 4
    assert api_client.delete("/api/account", headers=headers).status_code == 204
    assert not rows(db_session)


def metric(**values):
    return OperationMetric(operation="generate", mode="from_products", provider="gemini", outcome=values.pop("outcome", "success"),
        duration_ms=values.pop("duration_ms", 100), calls=1, attempts=1, finished_attempts=1,
        http_429=0, http_503=0, recovered_request=False, input_token_calls=0, output_token_calls=0,
        input_tokens=None, output_tokens=None, thought_tokens=None, total_tokens=None,
        difficulty=2, equipment="pot,other", occurred_at=values.pop("occurred_at", utc_now()), **values)


def test_period_uses_local_midnights_dst_and_inclusive_dates():
    now = datetime(2026, 3, 30, 12, tzinfo=timezone.utc)
    _, _, lower, upper = report_period("custom", "Europe/Berlin", date(2026, 3, 29), date(2026, 3, 29), now)
    assert (upper - lower).total_seconds() == 23 * 3600
    start, end, lower, upper = report_period("7d", "Europe/Moscow", now=datetime(2026, 12, 18, 22, tzinfo=timezone.utc))
    assert start == date(2026, 12, 13) and end == date(2026, 12, 19)
    assert lower.hour == 21 and upper.hour == 21


@pytest.mark.parametrize("period,zone,start,end", [
    ("custom", "UTC", None, None), ("bad", "UTC", None, None), ("today", "Bad/Zone", None, None),
    ("7d", "UTC", date(2026,12,1), None), ("custom", "UTC", date(2026,12,19), date(2026,12,20)),
    ("custom", "UTC", date(2026,8,1), date(2026,12,1)), ("custom", "UTC", date(2026,12,18), date(2026,12,17)),
])
def test_invalid_periods_are_rejected(period, zone, start, end):
    with pytest.raises(ValueError):
        report_period(period, zone, start, end, datetime(2026,12,18,12,tzinfo=timezone.utc))


def test_half_open_boundaries_latency_unknowns_and_retention(db_session, monkeypatch):
    now = datetime(2026,12,18,12,tzinfo=timezone.utc)
    lower = datetime(2026,12,17,21,tzinfo=timezone.utc)
    upper = lower + timedelta(days=1)
    for when, duration, outcome in [(lower-timedelta(microseconds=1), 1, "success"), (lower, 100, "success"),
        (lower+timedelta(seconds=1), 200, "refused"), (upper, 300, "success"), (now-timedelta(days=91), 999, "success")]:
        db_session.add(metric(occurred_at=when,duration_ms=duration,outcome=outcome))
    db_session.commit()
    report = operation_report(db_session, "today", "Europe/Moscow", now=now)
    assert report.totals.requests == 2 and report.totals.success_rate == .5
    assert report.totals.latency_p50_ms == 100 and report.totals.latency_p95_ms == 200
    assert report.totals.input_tokens is None and report.totals.unknown_input_calls == 2
    assert report.requested_difficulty == {"2": 2} and report.equipment == {"other": 2, "pot": 2}
    assert db_session.scalar(select(func.count()).select_from(OperationMetric)) == 4
    monkeypatch.setattr(metrics, "MAX_ROWS", 2)
    metrics.prune_metrics(db_session, now)
    db_session.commit()
    assert len(rows(db_session)) == 2


def test_admin_only_and_parameter_validation(api_client, monkeypatch):
    assert api_client.get("/api/admin/operations").status_code == 401
    account = register(api_client)
    headers = auth(account["access_token"])
    assert api_client.get("/api/admin/operations", headers=headers).status_code == 403
    monkeypatch.setenv("SMARTBITE_ADMIN_EMAILS", account["email"])
    for query in ("period=bad", "timezone=Bad/Zone", "period=custom", "start=invalid"):
        assert api_client.get("/api/admin/operations?"+query, headers=headers).status_code == 422
    report = api_client.get("/api/admin/operations", headers=headers).json()
    assert report["totals"]["success_rate"] is None
    assert report["repeat_presentations"] == {
        "one_or_more": 0, "two_or_more": 0, "three_or_more": 0, "multiple_days": 0,
    }


@pytest.mark.parametrize("error", [SQLAlchemyError("private database contents"), TypeError("private database contents")])
def test_metric_failure_does_not_change_successful_generation(api_client, vendor, monkeypatch, caplog, error):
    def fail(*_): raise error
    monkeypatch.setattr(metrics, "_persist", fail)
    assert generate(api_client).status_code == 200
    assert "operation_metrics_write_failed" in caplog.text
    assert "private database contents" not in caplog.text


@pytest.mark.parametrize("failure,expected", [(GenerationBusy(), "busy"), (GenerationTimedOut(), "timeout")])
def test_runner_rejections_have_no_provider_attempt(api_client, db_session, vendor, monkeypatch, failure, expected):
    class Runner:
        async def run(self, *_): raise failure
    monkeypatch.setattr(main, "generation_runner", Runner())
    assert generate(api_client).status_code == 503
    record, = rows(db_session)
    assert record.outcome == expected and record.calls == record.attempts == 0


def test_parallel_requests_keep_independent_outcome_context_and_usage(api_client, db_session, monkeypatch):
    barrier = Barrier(2)
    def opener(request, timeout):
        trace = request_id_context.get()
        barrier.wait(2)
        if trace == "metrics-B":
            raise HTTPError("https://synthetic.invalid",429,"private",{},BytesIO())
        assert trace == "metrics-A"
        return Vendor()(request, timeout)
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(GeminiRecipeJsonClient("key","model",opener)))
    runner = GenerationRunner(max_concurrent=2, timeout_seconds=5)
    monkeypatch.setattr(main, "generation_runner", runner)
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            return await asyncio.gather(*(client.post("/api/v1/recipes/generate",
                headers={"X-Request-ID": value}, json={"products":["рис","томат"]}) for value in ("metrics-A","metrics-B")))
    try:
        first, second = asyncio.run(scenario())
    finally:
        runner.shutdown()
    assert first.status_code == 200 and second.status_code == 503
    assert first.headers["X-Request-ID"] == "metrics-A" and second.headers["X-Request-ID"] == "metrics-B"
    records = rows(db_session)
    assert len(records) == 2
    success, = [row for row in records if row.outcome == "success"]
    failure, = [row for row in records if row.outcome == "provider_http"]
    assert success.input_tokens == 11 and success.http_429 == 0
    assert failure.input_tokens is None and failure.http_429 == 1


def test_usage_validation_and_closed_trace_never_invent_zero():
    trace = metrics.Trace("generate","from_products","qwen")
    token = metrics.current_trace.set(trace)
    try:
        metrics.provider_call()
        metrics.provider_usage({"a": True,"b":-1,"c":1.5,"d":"2"},("a","b","c","d"))
        assert trace.input_tokens is trace.output_tokens is None
        metrics.provider_usage({"a":0,"b":7},("a","b","c","d"))
        assert trace.input_tokens == 0 and trace.output_tokens == 7
        trace.finish("timeout")
        metrics.provider_call()
        metrics.provider_usage({"a":100},("a","b","c","d"))
        trace.finish("success")
        assert trace.calls == 1 and trace.input_tokens == 0 and trace.outcome == "timeout"
    finally:
        metrics.current_trace.reset(token)


def test_periodic_cleanup_closes_session_and_shutdown_does_not_wait_an_hour():
    commits, closes = [], []
    class Session:
        def __enter__(self): return self
        def __exit__(self, *_): closes.append(True)
        def execute(self, *_args, **_kwargs): pass
        def commit(self):
            commits.append(True)
            stop.set()
    async def scenario():
        nonlocal stop
        stop = asyncio.Event()
        await asyncio.wait_for(metrics.retention_loop(stop, Session, .001), 1)
        async with metrics.metrics_lifespan(None):
            pass
    stop = None
    asyncio.run(scenario())
    assert len(commits) == len(closes) == 1


def test_qwen_usage_is_recorded_without_gemini_fields():
    from app.qwen_adapter import QwenRecipeJsonClient
    trace = metrics.Trace("generate","preferences","qwen")
    token = metrics.current_trace.set(trace)
    try:
        client = QwenRecipeJsonClient("synthetic-key","synthetic-model", opener=lambda *_args,**_kwargs: Response({
            "choices":[{"message":{"content":"{}"}}],
            "usage":{"prompt_tokens":12,"completion_tokens":8,"total_tokens":20,"completion_tokens_details":{"reasoning_tokens":3}}
        }))
        assert client.request_json("private-input","{}") == "{}"
    finally:
        metrics.current_trace.reset(token)
    assert (trace.calls, trace.attempts, trace.finished_attempts) == (1,1,1)
    assert (trace.input_tokens,trace.output_tokens,trace.thought_tokens,trace.total_tokens) == (12,8,3,20)


def test_retry_in_review_recovers_one_user_request_not_two(api_client, db_session, vendor):
    vendor.failures = [0,503,0]
    assert generate(api_client, ai_review_enabled=True).status_code == 200
    parent, child = rows(db_session)
    assert parent.attempts == 1 and child.attempts == 2 and child.http_503 == 1
    assert parent.recovered_request is True and child.recovered_request is False
    totals = summarize([parent,child],request_latency=True)
    assert totals["requests"] == totals["recovered_requests"] == 1
    assert totals["provider_calls"] == 2 and totals["provider_attempts"] == 3


@pytest.mark.parametrize("initial", [True,False])
def test_legacy_flag_change_during_request_does_not_lose_or_duplicate_metric(api_client, db_session, monkeypatch, initial):
    account = register(api_client)
    headers = auth(account["access_token"])
    db_session.get(User, account["user_id"]).profile.collect_statistics = initial
    db_session.commit()
    api_client.put("/api/profile",headers=headers,json={"collect_statistics":initial})
    started, release = Event(), Event()
    def opener(request, timeout):
        started.set()
        assert release.wait(2)
        return Vendor()(request,timeout)
    monkeypatch.setattr(main,"generator",StructuredRecipeGenerator(GeminiRecipeJsonClient("key","model",opener)))
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://test") as client:
            active = asyncio.create_task(client.post("/api/recipes/generate",headers=headers,
                                        json={"mode":"from_products","products":["рис","томат"]}))
            for _ in range(100):
                if started.is_set(): break
                await asyncio.sleep(.005)
            assert started.is_set()
            changed = await client.put("/api/profile",headers=headers,json={"collect_statistics":not initial})
            assert changed.status_code == 200
            release.set()
            assert (await active).status_code == 200
    try:
        asyncio.run(scenario())
    finally:
        release.set()
    assert len(rows(db_session)) == 1
    assert rows(db_session)[0].outcome == "success"


@pytest.mark.parametrize("cancel", [True,False])
def test_late_provider_completion_does_not_rewrite_client_timeout_or_duplicate_metrics(db_session, cancel):
    from app.application.recipes import GenerateRecipeCommand
    started, release = Event(), Event()
    runner = GenerationRunner(max_concurrent=1,timeout_seconds=.1)
    def operation(*_):
        metrics.provider_call()
        with metrics.provider_attempt():
            started.set()
            release.wait(2)
    async def scenario():
        command = GenerateRecipeCommand("from_products",["рис"],None,[],[])
        task = asyncio.create_task(metrics.measured_run(db_session,None,runner,operation,command,object(),None))
        for _ in range(100):
            if started.is_set(): break
            await asyncio.sleep(.001)
        assert started.is_set()
        if cancel: task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else GenerationTimedOut):
            await task
        record, = rows(db_session)
        assert record.outcome == ("cancelled" if cancel else "timeout")
        assert record.attempts == 1 and record.finished_attempts == 0
    try:
        asyncio.run(scenario())
    finally:
        release.set()
        runner.shutdown()
    db_session.expire_all()
    record, = rows(db_session)
    assert record.finished_attempts == 0 and record.input_tokens is None


def test_metric_uses_operation_start_not_completion_date(api_client, db_session, vendor, monkeypatch):
    started = utc_now() - timedelta(days=1)
    monkeypatch.setattr(metrics, "utc_now", lambda: started)
    assert generate(api_client).status_code == 200
    record, = rows(db_session)
    assert record.occurred_at.replace(tzinfo=timezone.utc) == started


def test_late_review_never_holds_parent_lock_while_waiting_for_provider():
    from contextvars import copy_context
    from threading import Thread
    entered, release = Event(), Event()
    parent = metrics.Trace("generate","from_products","gemini")
    parent.finish("timeout")
    @metrics.observe_review
    def review():
        entered.set()
        release.wait(2)
    token = metrics.current_trace.set(parent)
    try:
        context = copy_context()
    finally:
        metrics.current_trace.reset(token)
    worker = Thread(target=context.run,args=(review,))
    worker.start()
    acquired = False
    try:
        assert entered.wait(1)
        acquired = parent.lock.acquire(timeout=.1)
        assert acquired, "Поздняя проверка не должна задерживать ответ о тайм-ауте."
    finally:
        if acquired: parent.lock.release()
        release.set()
        worker.join(1)
    assert not worker.is_alive() and parent.children == []
