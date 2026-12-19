"""HTTP-граница расчёта КБЖУ и поиска этикеток."""
from typing import Annotated, Literal
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field
from .nutrition import CATALOG, NutritionUnavailable, OpenFoodFactsCatalog, ProductNotFound, estimate, search_catalog

router = APIRouter(prefix="/api/nutrition", tags=["КБЖУ"])
labels = OpenFoodFactsCatalog()


class Label(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kcal: Annotated[float, Field(ge=0, le=1000, allow_inf_nan=False, strict=True)]
    protein: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False, strict=True)]
    fat: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False, strict=True)]
    carbs: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False, strict=True)]


class NutritionItem(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    quantity: str | None = Field(default=None, max_length=40)
    food_id: str | None = Field(default=None, max_length=40)
    grams: Annotated[float, Field(gt=0, le=10000, allow_inf_nan=False, strict=True)] | None = None
    label: Label | None = None


class EstimateRequest(BaseModel):
    items: list[NutritionItem] = Field(min_length=1, max_length=40)
    servings: int = Field(default=1, ge=1, le=20, strict=True)


class Facts(BaseModel):
    kcal: float
    protein: float
    fat: float
    carbs: float


class Food(BaseModel):
    search_terms: list[str] = Field(default_factory=list)
    clarification_terms: list[str] = Field(default_factory=list)
    id: str
    name: str
    per_100g: Facts
    source: str
    source_url: str | None
    kind: str


class CalculatedItem(BaseModel):
    match_status: Literal["matched", "selected", "needs_choice", "unknown"]
    candidate_ids: list[str]
    match_message: str | None
    name: str
    grams: float | None
    food_id: str | None
    product: Food | None
    nutrients: Facts | None


class NutritionResult(BaseModel):
    items: list[CalculatedItem]
    servings: int
    complete: bool
    missing: list[str]
    total: Facts
    per_serving: Facts | None
    note: str


@router.get("/catalog", response_model=list[Food])
def catalog(q: str = Query(default="", max_length=100),
            nutrition_catalog: Annotated[Literal["russian", "reference"], Header(alias="X-Nutrition-Catalog")] = "reference"):
    return search_catalog(q, include_russian=nutrition_catalog == "russian")


@router.get("/product/{barcode}", response_model=Food)
def product(barcode: str):
    try:
        return labels.get(barcode)
    except ProductNotFound as error:
        raise HTTPException(404, detail=str(error)) from error
    except NutritionUnavailable as error:
        raise HTTPException(503, detail=str(error)) from error


@router.post("/estimate", response_model=NutritionResult)
def calculate(request: EstimateRequest,
              nutrition_catalog: Annotated[Literal["russian", "reference"], Header(alias="X-Nutrition-Catalog")] = "reference"):
    try:
        return estimate([item.model_dump() for item in request.items], request.servings, labels,
                        prefer_russian=nutrition_catalog == "russian")
    except ProductNotFound as error:
        raise HTTPException(422, detail=str(error)) from error
    except NutritionUnavailable as error:
        raise HTTPException(503, detail=str(error)) from error
