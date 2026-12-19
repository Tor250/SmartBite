"""HTTP-граница разбора списка продуктов без генерации."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .product_input import ProductInputError, parse_products

router = APIRouter(prefix="/api/products", tags=["Продукты"])


class ProductText(BaseModel):
    text: str = Field(max_length=4000)


class ProductList(BaseModel):
    products: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(max_length=40)
    method: Literal["empty", "separators", "single", "dictionary"]


@router.post("/parse", response_model=ProductList)
def parse_product_text(request: ProductText):
    try:
        result = parse_products(request.text)
    except ProductInputError as error:
        raise HTTPException(422, detail=str(error)) from error
    return ProductList(products=result.products, method=result.method)
