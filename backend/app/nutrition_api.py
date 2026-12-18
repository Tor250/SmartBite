"""HTTP-граница расчёта КБЖУ и поиска этикеток."""
from typing import Annotated
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from .nutrition import CATALOG, NutritionUnavailable, OpenFoodFactsCatalog, ProductNotFound, estimate, normalized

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
    id: str
    name: str
    per_100g: Facts
    source: str
    source_url: str | None
    kind: str


class CalculatedItem(BaseModel):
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
def catalog(q: str = Query(default="", max_length=100)):
    search = normalized(q)
    return [product for product in CATALOG if not search or search in normalized(product["name"] + " " + " ".join(product["aliases"]))]


@router.get("/product/{barcode}", response_model=Food)
def product(barcode: str):
    try:
        return labels.get(barcode)
    except ProductNotFound as error:
        raise HTTPException(404, detail=str(error)) from error
    except NutritionUnavailable as error:
        raise HTTPException(503, detail=str(error)) from error


@router.post("/estimate", response_model=NutritionResult)
def calculate(request: EstimateRequest):
    try:
        return estimate([item.model_dump() for item in request.items], request.servings, labels)
    except ProductNotFound as error:
        raise HTTPException(422, detail=str(error)) from error
    except NutritionUnavailable as error:
        raise HTTPException(503, detail=str(error)) from error
