"""Открытый справочник словаря; пользовательские данные не читаются."""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from .exclusion_reference import exclusion_reference

router = APIRouter(tags=["Справка"])
Name = Annotated[str, Field(min_length=1, max_length=100)]


class ExclusionEntryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    aliases: list[Name] = Field(min_length=1, max_length=100)
    also_excludes: list[Name] = Field(max_length=200)


class ExclusionReferenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = 1
    total: int = Field(ge=1, le=200)
    items: list[ExclusionEntryResponse] = Field(min_length=1, max_length=200)


@router.get("/api/v1/food-exclusions", response_model=ExclusionReferenceResponse,
            responses={503: {"description": "Справочник временно недоступен"}})
def read_exclusion_reference(response: Response) -> ExclusionReferenceResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        entries = exclusion_reference()
        return ExclusionReferenceResponse(total=len(entries), items=[
            ExclusionEntryResponse(name=item.name, aliases=list(item.aliases),
                                   also_excludes=list(item.also_excludes)) for item in entries
        ])
    except Exception:
        raise HTTPException(503, detail={"code": "EXCLUSION_REFERENCE_UNAVAILABLE",
            "message": "Не удалось загрузить список пищевых исключений. Попробуйте ещё раз."},
            headers={"Cache-Control": "no-store"}) from None
