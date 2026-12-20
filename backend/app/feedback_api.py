"""Закрытая форма обратной связи без автоматического приложения вводных или профиля."""
from collections import deque
from datetime import timedelta, timezone
import json
from math import ceil
import re
from threading import Lock
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import get_db
from .generation_diagnostics import MAX_INPUT_BYTES, snapshot_input
from .models import FeedbackReport, Profile, User, utc_now
from .feedback_status import RETENTION_DAYS, MAX_ROWS, checked_status, retained_feedback_ids
ERROR_CODES = frozenset({
    "GENERATOR_BUSY", "GENERATOR_TIMEOUT", "GENERATOR_UNAVAILABLE", "RECIPE_REJECTED",
    "SAFETY_CHECK_UNAVAILABLE", "IMPORT_DELETED", "IMPORT_KEY_CONFLICT", "FEEDBACK_INVALID",
    "FEEDBACK_UNAVAILABLE", "FEEDBACK_RATE_LIMITED", "FEEDBACK_AUTH_REQUIRED", "NETWORK_ERROR", "CLIENT_TIMEOUT", "REQUEST_INVALID",
})
_SAFE_CODE = re.compile(r"^[A-Z0-9_]{1,64}$")


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["feedback", "problem"]
    comment: str = Field(strict=True, min_length=1, max_length=2000)
    request_id: str | None = Field(default=None, strict=True, max_length=64, pattern=r"^[A-Za-z0-9._-]{1,64}$")
    error_code: str | None = Field(default=None, strict=True, max_length=64)
    http_status: int | None = Field(default=None, strict=True, ge=100, le=599)
    occurred_at: AwareDatetime | None = None
    input: dict | None = None

    @field_validator("comment")
    @classmethod
    def meaningful_comment(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Добавьте непустой комментарий.")
        return value

    @field_validator("error_code")
    @classmethod
    def closed_error_code(cls, value):
        if value is None:
            return None
        return value if _SAFE_CODE.fullmatch(value) and value in ERROR_CODES else "unknown"

    @field_validator("input", mode="before")
    @classmethod
    def bounded_input(cls, value):
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Ввод должен быть объектом JSON.")
        try:
            size = len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise ValueError("Некорректный объект вводных.") from None
        if size > MAX_INPUT_BYTES:
            raise ValueError("Слишком большой объект вводных.")
        return snapshot_input(value)


class FeedbackReceipt(BaseModel):
    id: int
    status: Literal["received"] = "received"


class ClosedFeedbackRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def closed(request: Request):
            try:
                response = await handler(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            except RequestValidationError:
                return JSONResponse(status_code=422, headers={"Cache-Control": "no-store"},
                    content={"detail": {"code": "FEEDBACK_INVALID", "message": "Проверьте тип обращения, комментарий и приложенные вводные."}})
        return closed


class FeedbackLimiter:
    """Общий и аккаунтный скользящие лимиты; без IP, cookies и внешнего сервиса."""
    def __init__(self):
        self._lock = Lock()
        self._global = deque()
        self._accounts = {}

    def admit(self, user_id, now=None):
        now = monotonic() if now is None else now
        with self._lock:
            while self._global and self._global[0] <= now - 600:
                self._global.popleft()
            for owner, values in list(self._accounts.items()):
                while values and values[0] <= now - 60:
                    values.popleft()
                if not values:
                    del self._accounts[owner]
            retry = 0
            if len(self._global) >= 100:
                retry = max(retry, ceil(600 - (now - self._global[0])))
            values = self._accounts.get(user_id) if user_id is not None else None
            if values is not None and len(values) >= 10:
                retry = max(retry, ceil(60 - (now - values[0])))
            if retry:
                return max(1, retry)
            self._global.append(now)
            if user_id is not None:
                self._accounts.setdefault(user_id, deque()).append(now)
            return None


_limiter = FeedbackLimiter()


def get_feedback_limiter():
    return _limiter


async def get_feedback_user() -> User | None:
    """Приложение подставляет свою optional-auth dependency; по умолчанию гость."""
    return None




def _error(status, code, message, **headers):
    return HTTPException(status_code=status, detail={"code": code, "message": message},
                         headers={"Cache-Control": "no-store", **headers})


async def submit_feedback(payload: FeedbackRequest, db: Session = Depends(get_db),
                          user: User | None = Depends(get_feedback_user),
                          limiter: FeedbackLimiter = Depends(get_feedback_limiter)):
    retry = limiter.admit(user.id if user is not None else None)
    if retry is not None:
        raise _error(429, "FEEDBACK_RATE_LIMITED", "Слишком много обращений. Попробуйте позже.",
                     **{"Retry-After": str(retry)})
    try:
        if user is not None:
            db.execute(select(Profile.id).where(Profile.user_id == user.id).with_for_update())
            if db.scalar(select(User.id).where(User.id == user.id).with_for_update(read=True, key_share=True)) is None:
                raise _error(401, "FEEDBACK_AUTH_REQUIRED", "Войдите снова перед отправкой обращения.")
        record = FeedbackReport(
            user_id=user.id if user is not None else None, kind=payload.kind, comment=payload.comment,
            request_id=payload.request_id, error_code=payload.error_code, http_status=payload.http_status,
            client_occurred_at=payload.occurred_at,
            input_json=json.dumps(payload.input, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                if payload.input is not None else None,
        )
        db.add(record)
        db.flush()
        result = FeedbackReceipt(id=record.id)
        prune_feedback(db)
        db.commit()
        return result
    except HTTPException:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise
    except SQLAlchemyError:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise _error(503, "FEEDBACK_UNAVAILABLE", "Не удалось сохранить обращение. Попробуйте позже.") from None


def prune_feedback(db, now=None):
    """Удаляет старше тридцати суток и оставляет последние MAX_ROWS; commit делает caller."""
    now = now or utc_now()
    db.execute(delete(FeedbackReport).where(FeedbackReport.created_at < now - timedelta(days=RETENTION_DAYS)),
               execution_options={"synchronize_session": "fetch"})
    oldest = select(FeedbackReport.id).order_by(FeedbackReport.created_at.desc(), FeedbackReport.id.desc()).offset(MAX_ROWS)
    db.execute(delete(FeedbackReport).where(FeedbackReport.id.in_(oldest)),
               execution_options={"synchronize_session": False})


def forget_feedback(db, user_id):
    """Явное удаление владельца дополняет FK CASCADE без самостоятельного commit."""
    db.execute(delete(FeedbackReport).where(FeedbackReport.user_id == user_id),
               execution_options={"synchronize_session": "fetch"})


def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def list_feedback(db, *, limit=20, offset=0, report_id=None, kind=None, processing_status=None, now=None):
    """SELECT-only: список без содержимого; конкретный id раскрывает обращение оператору."""
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= MAX_ROWS:
        raise ValueError("Недопустимые границы списка обращений.")
    if report_id is not None and (type(report_id) is not int or report_id < 1):
        raise ValueError("Укажите положительный идентификатор обращения.")
    if kind is not None and (not isinstance(kind, str) or kind not in {"feedback", "problem"}):
        raise ValueError("Недопустимый тип обращения.")
    if processing_status is not None:
        checked_status(processing_status)
    now = now or utc_now()
    retained = retained_feedback_ids(now, max_rows=MAX_ROWS, retention_days=RETENTION_DAYS)
    columns = [
        FeedbackReport.id, FeedbackReport.created_at, FeedbackReport.kind, FeedbackReport.request_id,
        FeedbackReport.error_code, FeedbackReport.http_status, FeedbackReport.client_occurred_at,
        FeedbackReport.processing_status, FeedbackReport.processing_updated_at,
        FeedbackReport.user_id.is_not(None).label("registered_user"),
        FeedbackReport.input_json.is_not(None).label("input_attached"),
    ]
    if report_id is not None:
        columns.extend((FeedbackReport.user_id, FeedbackReport.comment, FeedbackReport.input_json))
    statement = select(*columns).where(FeedbackReport.id.in_(retained))
    if report_id is not None:
        statement = statement.where(FeedbackReport.id == report_id)
    if kind is not None:
        statement = statement.where(FeedbackReport.kind == kind)
    if processing_status is not None:
        statement = statement.where(FeedbackReport.processing_status == processing_status)
    statement = statement.order_by(FeedbackReport.created_at.desc(), FeedbackReport.id.desc()).limit(limit).offset(offset)
    with db.no_autoflush:
        rows = db.execute(statement).mappings().all()
    result = []
    for row in rows:
        item = dict(row)
        item["created_at"] = _iso(item["created_at"])
        item["client_occurred_at"] = _iso(item["client_occurred_at"])
        item["processing_status"] = checked_status(item["processing_status"])
        item["processing_updated_at"] = _iso(item["processing_updated_at"])
        if report_id is not None:
            raw = item.pop("input_json")
            try:
                item["input"] = snapshot_input(json.loads(raw)) if raw is not None else None
            except (ValueError, TypeError):
                item["input"] = None
                item["input_unavailable"] = True
        result.append(item)
    return result


def create_router(user_dependency=get_feedback_user):
    """Фиксирует auth dependency при сборке приложения без production dependency_overrides."""
    result = APIRouter(route_class=ClosedFeedbackRoute)

    @result.post("/api/feedback", status_code=201, response_model=FeedbackReceipt)
    async def send_feedback(payload: FeedbackRequest, db: Session = Depends(get_db),
                            user: User | None = Depends(user_dependency),
                            limiter: FeedbackLimiter = Depends(get_feedback_limiter)):
        return await submit_feedback(payload, db, user, limiter)

    return result


# Гостевой вариант удобен для изолированных тестов; приложение вызывает create_router со своей auth.
router = create_router()
