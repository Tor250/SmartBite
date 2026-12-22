"""Хранение уточнений КБЖУ без изменения ингредиентов и внешних запросов."""
from sqlalchemy.orm import Session
from . import nutrition_api
from .models import Recipe, RecipeNutritionItem, RecipeNutritionSettings
from .nutrition import KEYS, ProductNotFound, estimate
from .nutrition_api import EstimateRequest, Label, NutritionItem, NutritionResult


class SavedNutrition(EstimateRequest):
    result: NutritionResult
    saved: bool


class SnapshotCatalog:
    def __init__(self, rows: list[RecipeNutritionItem], prefer_stored: bool):
        self.products = {row.food_id: _product(row) for row in rows
                         if row.food_id and row.food_id.startswith(("off:", "ru:")) and row.product_name}
        self.prefer_stored = prefer_stored

    def selected(self, food_id: str, current: dict | None):
        stored = self.products.get(food_id)
        if self.prefer_stored and stored:
            return stored
        return current or stored

    def cached(self, barcode: str):
        stored = self.products.get("off:" + barcode)
        if self.prefer_stored and stored:
            return stored
        try:
            return nutrition_api.labels.cached(barcode)
        except ProductNotFound:
            if stored:
                return stored
            raise


def _product(row: RecipeNutritionItem):
    return dict(id=row.food_id, name=row.product_name, kind=row.kind,
                source=row.source, source_url=row.source_url,
                per_100g={key: getattr(row, key) for key in KEYS})


def _request(recipe: Recipe, settings: RecipeNutritionSettings | None):
    rows = {row.position: row for row in settings.items} if settings else {}
    items = []
    for position, ingredient in enumerate(recipe.ingredients):
        row = rows.get(position)
        label = Label(name=row.product_name, **{key: getattr(row, key) for key in KEYS}) if row and row.food_id == "manual" and row.product_name else None
        items.append(NutritionItem(**ingredient, food_id=row.food_id if row else None,
                                   grams=row.grams if row else None, label=label))
    return EstimateRequest(items=items, servings=settings.servings if settings else 1)


def read_settings(recipe: Recipe, prefer_russian: bool = False) -> SavedNutrition:
    settings = recipe.nutrition_settings
    request = _request(recipe, settings)
    result = estimate([item.model_dump() for item in request.items], request.servings,
                      SnapshotCatalog(settings.items if settings else [], prefer_stored=True), prefer_russian=prefer_russian)
    items = [NutritionItem(**{**item.model_dump(), "food_id": calculated["food_id"], "grams": calculated["grams"]})
             for item, calculated in zip(request.items, result["items"])]
    return SavedNutrition(items=items, servings=request.servings, result=result, saved=settings is not None)


def save_settings(db: Session, recipe: Recipe, request: EstimateRequest, prefer_russian: bool = False) -> SavedNutrition:
    expected = recipe.ingredients
    if len(request.items) != len(expected) or any(
        item.name != original["name"] or item.quantity != original["quantity"]
        for item, original in zip(request.items, expected)
    ):
        raise ValueError("Список ингредиентов изменился. Откройте рецепт заново и повторите расчёт.")
    settings = recipe.nutrition_settings
    result = estimate([item.model_dump() for item in request.items], request.servings,
                      SnapshotCatalog(settings.items if settings else [], prefer_stored=False), prefer_russian=prefer_russian)
    if settings is None:
        settings = RecipeNutritionSettings(servings=request.servings)
        recipe.nutrition_settings = settings
    else:
        settings.items.clear()
        db.flush()
        settings.servings = request.servings
    settings.kcal_per_serving = result["per_serving"]["kcal"] if result["complete"] else None
    for key in ("protein", "fat", "carbs"):
        setattr(settings, key + "_per_serving", result["per_serving"][key] if result["complete"] else None)
    for position, item in enumerate(result["items"]):
        product = item["product"]
        fields = dict(product_name=product["name"], source=product["source"],
                      source_url=product["source_url"], kind=product["kind"], **product["per_100g"]) if product else {}
        settings.items.append(RecipeNutritionItem(position=position, food_id=item["food_id"], grams=item["grams"], **fields))
    db.commit()
    return read_settings(recipe, prefer_russian=prefer_russian)
