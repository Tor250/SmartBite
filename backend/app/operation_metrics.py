"""Измерение операций и вызовов поставщика без сохранения содержимого."""
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
import logging
import os
import hashlib
import secrets
import json
from functools import cache
from pathlib import Path
from threading import RLock
from time import perf_counter
from datetime import datetime, timedelta
from sqlalchemy import delete, select

from . import attempt_budget
from .generation_diagnostics import snapshot_input, add_diagnostic, prune_diagnostics, forget_diagnostics
from .feedback_api import prune_feedback, forget_feedback
from .observability import request_id_context, operation_logger
from .models import OperationMetric, ProductActivity, Profile, UsageEvent, User, utc_now

RETENTION_DAYS = 90
MAX_ROWS = 50000
current_trace = ContextVar("smartbite_operation_trace", default=None)
logger = logging.getLogger("smartbite.metrics")
TOKEN_FIELDS = ("input_tokens", "output_tokens", "thought_tokens", "total_tokens")


@dataclass
class PresentationReceipt:
    """Квитанция ответа передаётся только в конкретный клиентский результат."""
    value: str | None = None


@dataclass
class Trace:
    operation: str
    mode: str
    provider: str
    started: float = field(default_factory=perf_counter)
    occurred_at: datetime = field(default_factory=lambda: utc_now())
    calls: int = 0
    input_token_calls: int = 0
    output_token_calls: int = 0
    attempts: int = 0
    finished_attempts: int = 0
    http_429: int = 0
    http_503: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    thought_tokens: int | None = None
    total_tokens: int | None = None
    request_id: str | None = None
    input_snapshot: dict | None = None
    stage: str = "unknown"
    reason_code: str = "unknown"
    provider_http_status: int | None = None
    outcome: str = "internal_error"
    duration_ms: float = 0
    closed: bool = False
    children: list = field(default_factory=list)
    lock: object = field(default_factory=RLock, repr=False)

    def finish(self, outcome):
        with self.lock:
            if self.closed:
                return
            self.outcome = outcome
            self.duration_ms = round(max(0, perf_counter() - self.started) * 1000, 2)
            self.closed = True


def provider_call():
    trace = current_trace.get()
    if trace is not None:
        with trace.lock:
            if not trace.closed:
                trace.calls += 1


@contextmanager
def provider_attempt():
    trace = current_trace.get()
    if trace is not None:
        with trace.lock:
            if not trace.closed:
                trace.attempts += 1
    status = None
    try:
        yield
    except BaseException as error:
        from urllib.error import HTTPError
        if isinstance(error, HTTPError):
            status = error.code
        raise
    finally:
        if trace is not None:
            with trace.lock:
                if not trace.closed:
                    trace.finished_attempts += 1
                    trace.http_429 += int(status == 429)
                    trace.http_503 += int(status == 503)


def provider_usage(metadata, fields, *, incomplete_fields=()):
    """Сохраняет известный расход; неполные попытки не дают полного учёта вызова."""
    trace = current_trace.get()
    if trace is None or not isinstance(metadata, dict):
        return
    with trace.lock:
        if trace.closed:
            return
        for destination, source in zip(TOKEN_FIELDS, fields):
            value = metadata.get(source)
            if type(value) is int and 0 <= value <= 2147483647:
                previous = getattr(trace, destination)
                setattr(trace, destination, (previous or 0) + value)
                if destination in {"input_tokens", "output_tokens"} and source not in incomplete_fields:
                    counter = "input_token_calls" if destination == "input_tokens" else "output_token_calls"
                    setattr(trace, counter, getattr(trace, counter) + 1)


def outcome_for(error):
    import asyncio
    from .generation_runner import GenerationBusy, GenerationTimedOut
    from .generator import RecipeRefusedError, _failure_details
    from .application.recipes import RecipeRequestError, RecipeSafetyCheckError
    from .recipe_review import ReviewRejected
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    if isinstance(error, (GenerationBusy, attempt_budget.AttemptLimit)):
        return "busy"
    if isinstance(error, GenerationTimedOut):
        return "timeout"
    if isinstance(error, RecipeRefusedError):
        return "refused"
    if isinstance(error, (RecipeRequestError, ReviewRejected)):
        return "validation_rejected"
    details = _failure_details(error)
    kind = details["failure_kind"]
    if kind in {"provider_http", "network", "timeout", "invalid_json", "invalid_response"}:
        return kind
    if isinstance(error, RecipeSafetyCheckError):
        return "check_unavailable"
    return "provider_response"


def observe_review(function):
    @wraps(function)
    def measured(*args, **kwargs):
        parent = current_trace.get()
        if parent is None:
            return function(*args, **kwargs)
        child = Trace("ai_review", parent.mode, parent.provider)
        with parent.lock:
            closed = parent.closed
            if not closed:
                parent.children.append(child)
        if closed:
            return function(*args, **kwargs)
        token = current_trace.set(child)
        outcome = "success"
        try:
            return function(*args, **kwargs)
        except BaseException as error:
            outcome = outcome_for(error)
            raise
        finally:
            child.finish(outcome)
            current_trace.reset(token)
    return measured


def _provider(generator):
    from .generator import DemoRecipeGenerator
    if isinstance(generator, DemoRecipeGenerator):
        return "demo"
    name = getattr(getattr(generator, "client", None), "provider_name", "custom")
    return name if name in {"gemini", "qwen"} else "custom"


@cache
def _standard_equipment():
    categories = {"Посуда для плиты": "cookware", "Выпечка": "baking",
                  "Техника": "appliance", "Принадлежности": "utensil"}
    catalog = json.loads((Path(__file__).parent / "data/cooking-equipment.json").read_text())
    known = {item["name"].casefold(): categories[item["category"]] for item in catalog}
    known.update({name.casefold(): code for name, code in {
        "Сковорода": "pan", "Кастрюля": "pot", "Плита": "stove", "Духовка": "oven",
        "Микроволновка": "microwave", "Без нагрева": "no_heat", "Мультиварка": "multicooker",
        "Аэрогриль": "air_fryer"}.items()})
    return known


def _equipment(values):
    # Редкие стандартные варианты группируются, свободные названия дают только «другое».
    known = _standard_equipment()
    return ",".join(sorted({known.get(value.strip().casefold(), "other") for value in (values or [])}))


def _requested_range(command):
    from .application.recipes import requested_difficulty_range
    try:
        return requested_difficulty_range(command.difficulty, command.difficulty_min, command.difficulty_max)
    except ValueError:
        return None, None


def prune_metrics(db, now=None):
    now = now or utc_now()
    db.execute(delete(OperationMetric).where(OperationMetric.occurred_at < now - timedelta(days=RETENTION_DAYS)), execution_options={"synchronize_session": "fetch"})
    oldest = select(OperationMetric.id).order_by(OperationMetric.occurred_at.desc(), OperationMetric.id.desc()).offset(MAX_ROWS)
    db.execute(delete(OperationMetric).where(OperationMetric.id.in_(oldest)), execution_options={"synchronize_session": False})
    db.execute(delete(ProductActivity).where(ProductActivity.occurred_at < now - timedelta(days=RETENTION_DAYS)), execution_options={"synchronize_session": "fetch"})
    oldest_activity = select(ProductActivity.id).order_by(ProductActivity.occurred_at.desc(), ProductActivity.id.desc()).offset(MAX_ROWS)
    db.execute(delete(ProductActivity).where(ProductActivity.id.in_(oldest_activity)), execution_options={"synchronize_session": False})


def forget_metrics(db, user_id):
    forget_diagnostics(db, user_id)
    forget_feedback(db, user_id)
    db.execute(delete(OperationMetric).where(OperationMetric.user_id == user_id))
    db.execute(delete(ProductActivity).where(ProductActivity.user_id == user_id))
    db.execute(delete(UsageEvent).where(UsageEvent.user_id == user_id))


def _persist(db, user, trace, command):
    # Технические счётчики общие; прежний флаг профиля больше не используется.
    if user is not None:
        db.execute(select(Profile.id).where(Profile.user_id == user.id).with_for_update())
        if db.scalar(select(User.id).where(User.id == user.id).with_for_update(read=True, key_share=True)) is None:
            return
    presentation = secrets.token_urlsafe(32) if trace.outcome == "success" else None
    presentation_hash = hashlib.sha256(presentation.encode()).hexdigest() if presentation else None
    minimum, maximum = _requested_range(command)
    traces = [trace, *trace.children]
    recovered = trace.outcome == "success" and any(item.attempts > item.calls for item in traces)
    for item in traces:
        with item.lock:
            db.add(OperationMetric(user_id=user.id if user else None,
                occurred_at=item.occurred_at,
                presentation_hash=presentation_hash if item is trace else None,
                operation=item.operation, mode=item.mode, provider=item.provider,
                outcome=item.outcome if item.closed else "timeout", duration_ms=item.duration_ms,
                calls=item.calls, attempts=item.attempts, finished_attempts=item.finished_attempts,
                input_token_calls=item.input_token_calls, output_token_calls=item.output_token_calls,
                http_429=item.http_429, http_503=item.http_503,
                recovered_request=(item is trace and recovered),
                difficulty=6 - command.difficulty if type(command.difficulty) is int and 1 <= command.difficulty <= 5 else None,
                difficulty_min=minimum, difficulty_max=maximum,
                equipment=_equipment(command.equipment),
                **{name: getattr(item, name) for name in TOKEN_FIELDS}))
    db.flush()
    # Снимок диагностики отделён от технических метрик и не ломает их запись.
    try:
        with db.begin_nested():
            add_diagnostic(db, user_id=user.id if user else None,
                request_id=trace.request_id, operation=trace.operation,
                mode=trace.mode, provider=trace.provider, outcome=trace.outcome,
                duration_ms=trace.duration_ms, input_snapshot=trace.input_snapshot or {},
                stage=trace.stage, reason_code=trace.reason_code,
                provider_http_status=trace.provider_http_status,
                app_version=os.getenv("SMARTBITE_APP_VERSION", "unknown"), now=trace.occurred_at)
            prune_diagnostics(db)
    except Exception:
        logger.warning("generation_diagnostic_write_failed")
    prune_metrics(db)
    db.commit()
    return presentation


async def measured_run(db, user, runner, function, command, generator, reviewer, *, receipt=None, diagnostic_input=None):
    request = getattr(command, "request", command)
    operation = getattr(command, "scope", "generate")
    from uuid import uuid4
    trace = Trace(operation, request.mode, _provider(generator),
        request_id=request_id_context.get() or uuid4().hex,
        input_snapshot=snapshot_input(diagnostic_input or {}))
    token = current_trace.set(trace)
    outcome = "success"
    try:
        with attempt_budget.budget.scope(user.id if user is not None else None):
            return await runner.run(function, command, generator, reviewer)
    except BaseException as error:
        outcome = outcome_for(error)
        from .application.recipes import RecipeRequestError
        from .generator import _failure_details
        details = _failure_details(error)
        trace.provider_http_status = details.get("provider_http_status")
        trace.reason_code = getattr(error, "reason_code", None) if isinstance(error, RecipeRequestError) else None
        trace.reason_code = trace.reason_code or details.get("provider_reason") or {"success": "none", "refused": "model_refusal", "validation_rejected": "review_rejected"}.get(outcome, outcome)
        trace.stage = ("input" if trace.reason_code in {"invalid_input", "unsupported_exclusion"} else
            "review" if trace.reason_code in {"review_rejected", "check_unavailable"} else
            "validation" if outcome == "validation_rejected" else
            "provider" if outcome in {"refused", "provider_http", "network", "invalid_json", "invalid_response", "provider_response"} else "execution")
        raise
    finally:
        if outcome == "success":
            trace.stage, trace.reason_code = "success", "none"
        trace.finish(outcome)
        operation_logger.info(json.dumps({
            "event": "recipe_operation_finished", "request_id": trace.request_id,
            "operation": trace.operation, "mode": trace.mode, "provider": trace.provider,
            "outcome": trace.outcome, "stage": trace.stage, "reason_code": trace.reason_code,
            "provider_http_status": trace.provider_http_status, "duration_ms": trace.duration_ms,
        }, ensure_ascii=False, separators=(",", ":")))
        for child in trace.children:
            if not child.closed:
                child.finish("timeout" if outcome == "timeout" else "cancelled")
        current_trace.reset(token)
        try:
            presentation = _persist(db, user, trace, request)
            if receipt is not None:
                receipt.value = presentation
        except Exception:
            db.rollback()
            logger.warning("operation_metrics_write_failed")


async def retention_loop(stop, session_factory, interval_seconds=3600):
    """Чистит метрики раз в час; завершение приложения будит ожидание сразу."""
    import asyncio
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
        except TimeoutError:
            try:
                with session_factory() as db:
                    prune_metrics(db)
                    prune_diagnostics(db)
                    prune_feedback(db)
                    db.commit()
            except Exception:
                logger.warning("operation_metrics_cleanup_failed")


@asynccontextmanager
async def metrics_lifespan(_app):
    import asyncio
    from .database import SessionLocal
    stop = asyncio.Event()
    worker = asyncio.create_task(retention_loop(stop, SessionLocal))
    try:
        yield
    finally:
        stop.set()
        await worker
