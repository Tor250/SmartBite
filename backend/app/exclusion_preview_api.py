"""Разбор перед подбором: только тело запроса, без профиля, БД и поставщика."""

from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .exclusion_preview import preview_exclusions

HEADERS = {"Cache-Control": "no-store"}
Name = Annotated[str, Field(strict=True, min_length=1, max_length=100)]


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exclusions: list[Annotated[str, Field(strict=True, max_length=1000)]] = Field(max_length=90)

    @model_validator(mode="after")
    def bounded_text(self):
        if sum(map(len, self.exclusions)) > 10000:
            raise ValueError("Слишком длинный список исключений.")
        return self


class PreviewItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    also_excludes: list[Name] = Field(max_length=200)


class PreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    status: Literal["empty", "resolved", "incomplete"]
    items: list[PreviewItemResponse] = Field(max_length=512)
    unknown: list[Annotated[str, Field(strict=True, min_length=1, max_length=1000)]] = Field(max_length=5000)
    total_excluded: int = Field(strict=True, ge=0, le=512)


def failure(status, code, message):
    return JSONResponse(status_code=status, headers=HEADERS, content={"detail": {"code": code, "message": message}})


class PreviewRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def closed(request: Request):
            try:
                response = await handler(request)
                response.headers.update(HEADERS)
                return response
            except RequestValidationError:
                return failure(422, "EXCLUSION_PREVIEW_INVALID", "Проверьте список пищевых исключений. Допустимо до 90 пунктов по 1000 символов и до 10000 символов всего.")
            except Exception:
                return failure(503, "EXCLUSION_PREVIEW_UNAVAILABLE", "Не удалось разобрать пищевые исключения. Попробуйте ещё раз позже.")

        return closed


router = APIRouter(route_class=PreviewRoute, tags=["Пищевые исключения"])


@router.post("/api/v1/food-exclusions/preview", response_model=PreviewResponse,
    responses={422: {"description": "Некорректный список"}, 503: {"description": "Разбор временно недоступен"}})
def preview(body: PreviewRequest):
    return PreviewResponse(**asdict(preview_exclusions(body.exclusions)))
