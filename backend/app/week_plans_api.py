"""REST-контракт личного меню; содержимое рецептов выдаёт прежний API проверки."""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .database import get_db
from .models import User
from .week_plans import Entry, InvalidPlan, PlanConflict, plan_page, read_plan, replace_plan, week_date

HEADERS = {"Cache-Control": "no-store", "Vary": "Authorization"}
Number = Annotated[int, Field(strict=True, ge=1, le=2147483647)]


class PlanEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot: int = Field(strict=True, ge=0, le=20)
    id: Number | None
    batches: int = Field(strict=True, ge=1, le=10)
    done: bool = Field(strict=True)


class PlanWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(strict=True, ge=0, le=2147483646)
    entries: list[PlanEntry] = Field(max_length=21)

    @model_validator(mode="after")
    def unique_slots(self):
        if len({entry.slot for entry in self.entries}) != len(self.entries):
            raise ValueError("В каждом приёме пищи допускается одно блюдо.")
        return self


class PlanRead(BaseModel):
    week: str
    version: int = Field(ge=0, le=2147483647)
    entries: list[PlanEntry] = Field(max_length=21)


class WeekSummary(BaseModel):
    week: str
    version: Number
    dishes: int = Field(ge=1, le=21)


class PlanPage(BaseModel):
    items: list[WeekSummary] = Field(max_length=50)
    next_before: str | None


def failure(status: int, code: str, message: str):
    return JSONResponse(status_code=status, headers=HEADERS, content={"detail": {"code": code, "message": message}})


class PlanRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def closed(request: Request):
            try:
                response = await handler(request)
                response.headers.update(HEADERS)
                return response
            except PlanConflict:
                return failure(409, "WEEK_CONFLICT", "Неделя уже изменена. Откройте сохранённый план перед следующей правкой.")
            except InvalidPlan as error:
                return failure(422, "WEEK_INVALID", str(error))
            except RequestValidationError:
                return failure(422, "WEEK_INVALID", "Проверьте понедельник недели, выбранные рецепты и количество блюд.")
            except (SQLAlchemyError, ResponseValidationError):
                return failure(503, "WEEK_UNAVAILABLE", "Не удалось прочитать или сохранить меню. Обновите сохранённый план перед повтором.")
            except HTTPException as error:
                if error.status_code in {401, 403}:
                    return failure(error.status_code, "WEEK_AUTH_REQUIRED", "Для личного меню нужен вход в подтверждённый аккаунт.")
                error.headers = {**(error.headers or {}), **HEADERS}
                raise

        return closed


def create_router(user_dependency):
    if not callable(user_dependency):
        raise ValueError("Нужна проверка подтверждённой сессии.")
    router = APIRouter(route_class=PlanRoute, tags=["Меню на неделю"])
    responses = {401: {"description": "Нужен вход"}, 403: {"description": "Нужно подтверждение почты"},
        409: {"description": "Версия плана изменилась"}, 422: {"description": "Некорректный план"},
        503: {"description": "Хранилище недоступно"}}

    @router.get("/api/week-plans", response_model=PlanPage, responses=responses)
    async def weeks(before: str | None = Query(default=None, max_length=10), limit: int = Query(default=20, ge=1, le=50),
                    db: Session = Depends(get_db), user: User = Depends(user_dependency)):
        return plan_page(db, user.id, week_date(before) if before is not None else None, limit)

    @router.get("/api/week-plans/{week}", response_model=PlanRead, responses=responses)
    async def read(week: str, db: Session = Depends(get_db), user: User = Depends(user_dependency)):
        return asdict(read_plan(db, user.id, week_date(week)))

    @router.put("/api/week-plans/{week}", response_model=PlanRead, responses=responses)
    async def write(week: str, body: PlanWrite, db: Session = Depends(get_db), user: User = Depends(user_dependency)):
        try:
            result = replace_plan(db, user.id, week_date(week), body.expected_version,
                tuple(Entry(**entry.model_dump()) for entry in body.entries))
            db.commit()
            return asdict(result)
        except IntegrityError:
            db.rollback()
            raise PlanConflict() from None
        except Exception:
            db.rollback()
            raise

    return router
