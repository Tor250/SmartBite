"""Закрытый список обращений аккаунта; гостевая отправка остаётся отдельной."""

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
from .my_feedback import personal_feedback_page

ProcessingStatus = Literal["new", "in_progress", "closed"]
FeedbackKind = Literal["feedback", "problem"]
_HEADERS = {"Cache-Control": "no-store", "Vary": "Authorization"}


class PersonalFeedbackItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    id: int = Field(strict=True, gt=0, le=9_007_199_254_740_991)
    kind: FeedbackKind
    comment: str = Field(strict=True, min_length=1, max_length=2000)
    created_at: AwareDatetime
    processing_status: ProcessingStatus
    processing_updated_at: AwareDatetime | None
    input_attached: bool = Field(strict=True)


class PersonalFeedbackPageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[PersonalFeedbackItemResponse]
    total: int = Field(strict=True, ge=0, le=5000)
    page: int = Field(strict=True, ge=1, le=5000)
    page_size: int = Field(strict=True, ge=1, le=50)
    retention_days: int = Field(strict=True, ge=1, le=365)


def _failure(status, code, message):
    return JSONResponse(status_code=status, headers=_HEADERS,
                        content={"detail": {"code": code, "message": message}})


class PersonalFeedbackRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def closed(request: Request):
            try:
                response = await handler(request)
                response.headers.update(_HEADERS)
                return response
            except RequestValidationError:
                return _failure(422, "FEEDBACK_INVALID", "Проверьте фильтры и номер страницы обращений.")
            except ResponseValidationError:
                return _failure(503, "FEEDBACK_UNAVAILABLE", "Не удалось загрузить ваши обращения. Попробуйте позже.")
            except SQLAlchemyError:
                # Сбой SQL возможен уже в auth dependency, до входа в обработчик.
                return _failure(503, "FEEDBACK_UNAVAILABLE", "Не удалось загрузить ваши обращения. Попробуйте позже.")
            except HTTPException as error:
                if error.status_code in {401, 403}:
                    message = "Войдите снова, чтобы увидеть свои обращения." if error.status_code == 401 else "Подтвердите адрес электронной почты, чтобы увидеть свои обращения."
                    return _failure(error.status_code, "FEEDBACK_AUTH_REQUIRED", message)
                error.headers = {**(error.headers or {}), **_HEADERS}
                raise

        return closed


def create_router(user_dependency):
    """Приложение обязано передать подтверждённую auth dependency при сборке."""
    router = APIRouter(route_class=PersonalFeedbackRoute)

    @router.get("/api/feedback/mine", response_model=PersonalFeedbackPageResponse,
                responses={401: {"description": "Нужен вход"}, 403: {"description": "Нужно подтверждение адреса"},
                           503: {"description": "Список временно недоступен"}})
    async def mine(page: int = Query(default=1, ge=1, le=5000),
                   page_size: int = Query(default=20, ge=1, le=50),
                   kind: FeedbackKind | None = None, processing_status: ProcessingStatus | None = None,
                   db: Session = Depends(get_db), user: User = Depends(user_dependency)):
        if user is None:
            raise HTTPException(status_code=401)
        try:
            result = personal_feedback_page(db, user_id=user.id, page=page, page_size=page_size,
                                            kind=kind, processing_status=processing_status)
            return PersonalFeedbackPageResponse(
                items=[PersonalFeedbackItemResponse.model_validate(row) for row in result.items],
                total=result.total, page=result.page, page_size=result.page_size,
                retention_days=result.retention_days,
            )
        except (SQLAlchemyError, ValueError):
            raise HTTPException(status_code=503, headers=_HEADERS,
                                detail={"code": "FEEDBACK_UNAVAILABLE", "message": "Не удалось загрузить ваши обращения. Попробуйте позже."}) from None

    return router
