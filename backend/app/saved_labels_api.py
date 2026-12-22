"""Закрытый список ручных этикеток аккаунта; без обращения к внешнему каталогу."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import get_db
from .models import User
from .saved_labels import saved_label_list

_HEADERS = {"Cache-Control": "no-store", "Vary": "Authorization"}


class SavedLabelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    key: str = Field(strict=True, pattern=r"^[1-9]\d{0,18}:(?:[0-9]|[1-3][0-9])$", max_length=22)
    name: str = Field(strict=True, min_length=1, max_length=200)
    kcal: float = Field(ge=0, le=1000, strict=True, allow_inf_nan=False)
    protein: float = Field(ge=0, le=100, strict=True, allow_inf_nan=False)
    fat: float = Field(ge=0, le=100, strict=True, allow_inf_nan=False)
    carbs: float = Field(ge=0, le=100, strict=True, allow_inf_nan=False)
    recipe_created_at: AwareDatetime


class SavedLabelsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[SavedLabelResponse] = Field(max_length=20)
    recipe_limit: int = Field(strict=True, ge=1, le=200)
    item_limit: int = Field(strict=True, ge=1, le=20)
    limited: bool = Field(strict=True)
    has_sources: bool = Field(strict=True)
    nutrient_basis: Literal["100g"]


def _failure(status, code, message):
    return JSONResponse(status_code=status, headers=_HEADERS, content={"detail": {"code": code, "message": message}})


class SavedLabelsRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def closed(request: Request):
            try:
                response = await handler(request)
                response.headers.update(_HEADERS)
                return response
            except (SQLAlchemyError, ResponseValidationError):
                return _failure(503, "SAVED_LABELS_UNAVAILABLE", "Не удалось загрузить сохранённые этикетки. Попробуйте позже.")
            except RequestValidationError:
                return _failure(422, "SAVED_LABELS_INVALID", "Поиск по этикеткам должен содержать не более 200 символов.")
            except HTTPException as error:
                if error.status_code in {401, 403}:
                    return _failure(error.status_code, "SAVED_LABELS_AUTH_REQUIRED", "Для своих сохранённых этикеток нужен вход в подтверждённый аккаунт.")
                error.headers = {**(error.headers or {}), **_HEADERS}
                raise

        return closed


def create_router(user_dependency):
    if not callable(user_dependency):
        raise ValueError("Нужна проверка подтверждённой сессии.")
    router = APIRouter(route_class=SavedLabelsRoute)

    @router.get("/api/nutrition/saved-labels", response_model=SavedLabelsResponse,
                responses={401: {"description": "Нужен вход"}, 403: {"description": "Нужно подтверждение адреса"},
                           503: {"description": "Список временно недоступен"}})
    async def labels(q: str = Query(default="", max_length=200),
                     db: Session = Depends(get_db), user: User = Depends(user_dependency)):
        if user is None:
            raise HTTPException(401)
        try:
            value = saved_label_list(db, user_id=user.id, query=q)
            return SavedLabelsResponse(items=[SavedLabelResponse.model_validate(row) for row in value.items],
                                       recipe_limit=value.recipe_limit, item_limit=value.item_limit,
                                       limited=value.limited, has_sources=value.has_sources, nutrient_basis=value.nutrient_basis)
        except (ValueError, SQLAlchemyError):
            raise HTTPException(503, headers=_HEADERS,
                                detail={"code": "SAVED_LABELS_UNAVAILABLE", "message": "Не удалось загрузить сохранённые этикетки. Попробуйте позже."}) from None

    return router
