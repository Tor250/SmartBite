"""Подбор из личной книги: ограниченные SQL-выборки и прежняя проверка состава."""
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from .book_recommendations import BookCandidate, BookSuggestion, rank_saved_recipes
from .generator import RecipeDraft, RecipeIngredient, RecipeStep
from .models import Profile, Recipe, RecipeRating, User, utc_now

CANDIDATE_LIMIT = 200
RECENT_LIMIT = 20


@dataclass(frozen=True)
class BookSelection:
    recipes: dict[int, Recipe]
    ratings: dict[int, RecipeRating]
    suggestions: list[BookSuggestion]
    personalization_enabled: bool
    considered: int


class _StoredDraft:
    """Возвращает только сохранённый результат, без внешнего генератора."""

    def __init__(self, draft: RecipeDraft):
        self.draft = draft

    def generate(self, *_):
        return self.draft


def _passes_current_checks(recipe: Recipe, exclusions: list[str]) -> bool:
    ingredients = [RecipeIngredient(item.name, item.quantity) for item in recipe.ingredient_rows]
    draft = RecipeDraft(
        title=recipe.title, ingredients=ingredients,
        preparation_time_minutes=recipe.preparation_time_minutes,
        steps=[RecipeStep(item.instruction, item.duration_minutes) for item in recipe.step_rows],
        missing_products=recipe.missing_products,
        estimated_difficulty=recipe.estimated_difficulty,
    )
    command = GenerateRecipeCommand(
        mode=recipe.mode, products=[item.name for item in ingredients],
        description="Проверка сохранённого рецепта", preferences=[],
        exclusions=list(dict.fromkeys(exclusions + recipe.request_exclusions)),
    )
    try:
        # Запас здесь означает состав сохранённого рецепта, а не наличие продуктов дома.
        generate_recipe(command, _StoredDraft(draft))
    except RecipeRequestError:
        return False
    return True


def select_from_book(db: Session, user: User, *, limit: int = 3) -> BookSelection:
    profile = db.scalar(select(Profile).where(Profile.user_id == user.id)
                        .options(selectinload(Profile.settings))
                        .execution_options(populate_existing=True))
    use_preferences = bool(profile and profile.use_preferences)
    learn = bool(profile and profile.learn_from_feedback)
    preferences = profile.preferences if use_preferences else []
    exclusions = list(dict.fromkeys(profile.exclusions + profile.allergies)) if profile else []
    query = select(Recipe).where(Recipe.user_id == user.id, Recipe.is_saved.is_(True))
    query = query.order_by(Recipe.created_at.desc(), Recipe.id.desc()).limit(CANDIDATE_LIMIT)
    query = query.options(*(selectinload(getattr(Recipe, name)) for name in (
        "input_product_rows", "ingredient_rows", "step_rows", "missing_product_rows",
        "equipment_rows", "request_settings", "nutrition_settings")))
    records = list(db.scalars(query).all())
    # При отказе от оценок не читаем даже их строки. Чужие оценки не загружаются.
    ratings_by_recipe = {}
    if learn and records:
        ratings_by_recipe = {
            rating.recipe_id: rating for rating in db.scalars(select(RecipeRating).where(
                RecipeRating.user_id == user.id,
                RecipeRating.recipe_id.in_([recipe.id for recipe in records]),
            )).all()
        }
    recent_titles = []
    if profile and learn and profile.save_history:
        now = utc_now()
        recent_titles = list(db.scalars(select(Recipe.title).where(
            Recipe.user_id == user.id, Recipe.created_at >= now - timedelta(days=7),
            Recipe.created_at <= now).order_by(Recipe.created_at.desc(), Recipe.id.desc())
            .limit(RECENT_LIMIT)).all())
    recipes = {}
    ratings = {}
    candidates = []
    for recipe in records:
        if not _passes_current_checks(recipe, exclusions):
            continue
        recipes[recipe.id] = recipe
        rating = ratings_by_recipe.get(recipe.id)
        if rating:
            ratings[recipe.id] = rating
        candidates.append(BookCandidate(
            recipe_id=recipe.id, title=recipe.title,
            ingredients=tuple(item.name for item in recipe.ingredient_rows),
            created_at=recipe.created_at,
            liked=rating.liked if rating else None,
            suitable=rating.suitable if rating else None,
            taste_score=rating.taste_score if rating else None,
        ))
    suggestions = rank_saved_recipes(candidates, preferences=preferences,
                                    use_preferences=use_preferences, learn_from_feedback=learn,
                                    recent_titles=recent_titles, limit=limit)
    return BookSelection(recipes, ratings, suggestions, use_preferences or learn, len(records))
