"""Условия SQL-фильтрации библиотеки до подсчёта и пагинации."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from .models import Recipe, RecipeNutritionSettings, RecipeRating


def taste_conditions(*, taste="any", user_id=None):
    """Явный фильтр собственной оценки; не зависит от настроек обучения."""
    if not isinstance(taste, str) or taste not in {"any", "high", "medium", "low", "unrated"}:
        raise ValueError("Выберите оценку вкуса из списка.")
    if taste == "any":
        return []
    if type(user_id) is not int or user_id < 1:
        raise ValueError("Для фильтра по вкусу нужен владелец библиотеки.")
    own = select(RecipeRating.id).where(
        RecipeRating.recipe_id == Recipe.id, RecipeRating.user_id == user_id,
    ).correlate(Recipe)
    if taste == "unrated":
        return [~own.where(RecipeRating.taste_score.is_not(None)).exists()]
    low, high = {"high": (4, 5), "medium": (3, 3), "low": (1, 2)}[taste]
    return [own.where(RecipeRating.taste_score.between(low, high)).exists()]


def library_conditions(*, difficulty_min=None, difficulty_max=None, difficulty_state="any",
                       kcal_min=None, kcal_max=None, kcal_state="any", time_min=None, time_max=None,
                       mode=None, created_from: date | None = None, created_to: date | None = None,
                       timezone_name="Europe/Moscow", taste="any", rating_user_id=None):
    for low, high in ((difficulty_min, difficulty_max), (kcal_min, kcal_max), (time_min, time_max)):
        if low is not None and high is not None and low > high:
            raise ValueError("Начало диапазона не должно быть больше конца.")
    if difficulty_state == "unknown" and (difficulty_min is not None or difficulty_max is not None):
        raise ValueError("Для рецептов без оценки уберите диапазон сложности.")
    if kcal_state == "unknown" and (kcal_min is not None or kcal_max is not None):
        raise ValueError("Для рецептов без полного расчёта уберите диапазон калорий.")
    if mode is not None and mode not in {"from_products", "preferences"}:
        raise ValueError("Неизвестный режим подбора рецепта.")
    if created_from is not None and created_to is not None and created_from > created_to:
        raise ValueError("Начало периода не должно быть позже конца.")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as error:
        raise ValueError("Укажите известный часовой пояс, например Europe/Moscow.") from error

    conditions = []
    if mode is not None:
        conditions.append(Recipe.mode == mode)
    try:
        if created_from is not None:
            start = datetime.combine(created_from, time.min, tzinfo=zone).astimezone(timezone.utc)
            conditions.append(Recipe.created_at >= start)
        if created_to is not None:
            # Следующая местная полночь, а не +24 часа UTC: учитываем смену времени.
            end = datetime.combine(created_to + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
            conditions.append(Recipe.created_at < end)
    except (OverflowError, ValueError) as error:
        raise ValueError("Дата выходит за поддерживаемый диапазон.") from error
    difficulty = func.coalesce(Recipe.personal_difficulty, Recipe.estimated_difficulty)
    if difficulty_state == "unknown":
        conditions.append(difficulty.is_(None))
    elif difficulty_state == "rated":
        conditions.append(difficulty.is_not(None))
    for value, expression in ((difficulty_min, difficulty.__ge__), (difficulty_max, difficulty.__le__),
                              (time_min, Recipe.preparation_time_minutes.__ge__),
                              (time_max, Recipe.preparation_time_minutes.__le__)):
        if value is not None:
            conditions.append(expression(value))

    complete = Recipe.nutrition_settings.has(RecipeNutritionSettings.kcal_per_serving.is_not(None))
    if kcal_state == "unknown":
        conditions.append(~complete)
    elif kcal_state == "complete":
        conditions.append(complete)
    for value, expression in ((kcal_min, RecipeNutritionSettings.kcal_per_serving.__ge__),
                              (kcal_max, RecipeNutritionSettings.kcal_per_serving.__le__)):
        if value is not None:
            conditions.append(Recipe.nutrition_settings.has(expression(value)))
    conditions.extend(taste_conditions(taste=taste, user_id=rating_user_id))
    return conditions
