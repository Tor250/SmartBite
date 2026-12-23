"""Повторное использование собственных ручных этикеток без новой записи или расчёта."""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import unicodedata

from sqlalchemy import func, select

from .models import Recipe, RecipeNutritionItem

MAX_RECIPES = 200
MAX_ITEMS = 20


@dataclass(frozen=True)
class SavedLabel:
    key: str
    name: str
    kcal: float
    protein: float
    fat: float
    carbs: float
    recipe_created_at: datetime


@dataclass(frozen=True)
class SavedLabelList:
    items: tuple[SavedLabel, ...]
    recipe_limit: int
    item_limit: int
    limited: bool
    has_sources: bool
    nutrient_basis: str = "100g"


def _number(value, maximum):
    if type(value) not in {int, float} or not 0 <= value <= maximum or not math.isfinite(value):
        raise ValueError("Некорректная сохранённая этикетка.")
    return float(value)


def _utc(value):
    if not isinstance(value, datetime):
        raise ValueError("Некорректная дата исходного рецепта.")
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def saved_label_list(db, *, user_id, query=""):
    """Владелец и наличие ручной этикетки отбираются до лимита рецептов."""
    if type(user_id) is not int or user_id < 1:
        raise ValueError("Нужен владелец сохранённых этикеток.")
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError("Проверьте поиск по этикеткам.")
    search = " ".join(unicodedata.normalize("NFKC", query).lower().replace("ё", "е").split())
    if type(MAX_RECIPES) is not int or not 1 <= MAX_RECIPES <= 200:
        raise ValueError("Некорректный лимит исходных рецептов.")
    if type(MAX_ITEMS) is not int or not 1 <= MAX_ITEMS <= 20:
        raise ValueError("Некорректный лимит этикеток.")
    manual = select(RecipeNutritionItem.recipe_id).where(
        RecipeNutritionItem.recipe_id == Recipe.id, RecipeNutritionItem.food_id == "manual",
    ).correlate(Recipe).exists()
    cohort = select(
        Recipe.id.label("recipe_id"), Recipe.created_at.label("recipe_created_at"),
        func.count().over().label("total_recipes"),
    ).where(Recipe.user_id == user_id, manual).order_by(
        Recipe.created_at.desc(), Recipe.id.desc(),
    ).limit(MAX_RECIPES).correlate(None).subquery()
    statement = select(
        cohort.c.recipe_id, cohort.c.recipe_created_at, cohort.c.total_recipes,
        RecipeNutritionItem.position, RecipeNutritionItem.product_name,
        RecipeNutritionItem.kcal, RecipeNutritionItem.protein,
        RecipeNutritionItem.fat, RecipeNutritionItem.carbs,
    ).select_from(RecipeNutritionItem).join(cohort, RecipeNutritionItem.recipe_id == cohort.c.recipe_id).where(
        RecipeNutritionItem.food_id == "manual",
    ).order_by(cohort.c.recipe_created_at.desc(), cohort.c.recipe_id.desc(), RecipeNutritionItem.position)
    items, seen, limited, has_sources = [], set(), False, False
    with db.no_autoflush:
        result = db.execute(statement)
        try:
            for row in result.mappings():
                total, identity, position = row["total_recipes"], row["recipe_id"], row["position"]
                if type(total) is not int or total < 1 or type(identity) is not int or not 1 <= identity <= 2**63 - 1:
                    raise ValueError("Некорректная сохранённая этикетка.")
                if type(position) is not int or not 0 <= position < 40:
                    raise ValueError("Некорректная сохранённая этикетка.")
                name = row["product_name"]
                if not isinstance(name, str) or not name.strip() or len(name) > 200:
                    raise ValueError("Некорректная сохранённая этикетка.")
                has_sources = True
                limited = limited or total > MAX_RECIPES
                # Поиск по ограниченному собственному набору выполняется до лимита
                # результатов. LIKE/wildcards и обращения к внешнему каталогу нет.
                searchable = " ".join(unicodedata.normalize("NFKC", name).lower().replace("ё", "е").split())
                if search not in searchable:
                    continue
                facts = tuple(_number(row[key], 1000 if key == "kcal" else 100)
                              for key in ("kcal", "protein", "fat", "carbs"))
                normalized = " ".join(unicodedata.normalize("NFKC", name).casefold().replace("ё", "е").split())
                fingerprint = (normalized, *facts)
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                if len(items) == MAX_ITEMS:
                    limited = True
                    break
                items.append(SavedLabel(f"{identity}:{position}", name.strip(), *facts, _utc(row["recipe_created_at"])))
        finally:
            result.close()
    return SavedLabelList(tuple(items), MAX_RECIPES, MAX_ITEMS, limited, has_sources)
