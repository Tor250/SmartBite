"""Доработка рецепта с сохранением исходных условий подбора."""

from collections import Counter
from dataclasses import asdict, dataclass, replace
import json

from .recipes import GenerateRecipeCommand, GeneratedRecipe, RecipeRequestError, generate_recipe
from ..generator import RecipeDraft, RecipeGenerator, RecipeIngredient
from ..safety import canonical_name, normalize_ingredient_name
from ..recipe_review import RecipeReviewer


@dataclass(frozen=True)
class RefineRecipeCommand:
    source: RecipeDraft
    request: GenerateRecipeCommand
    scope: str
    instruction: str


def _composition(ingredients: list[RecipeIngredient]) -> Counter:
    return Counter((
        canonical_name(item.name) or normalize_ingredient_name(item.name),
        "".join((item.quantity or "").casefold().split()).replace(",", "."),
    ) for item in ingredients)


def refine_recipe(command: RefineRecipeCommand, generator: RecipeGenerator, reviewer: RecipeReviewer | None = None) -> GeneratedRecipe:
    instruction = command.instruction.strip()
    if not instruction:
        raise RecipeRequestError("Напишите, что изменить или уточнить в рецепте.")
    directions = {
        "clarify": "Подробнее объясни приготовление с учётом вопроса. Сохрани состав и количества ингредиентов.",
        "adjust": "Сохрани основу исходного блюда и внеси указанные изменения.",
        "replace": "Предложи другой рецепт, сохранив условия подбора.",
    }
    if command.scope not in directions:
        raise RecipeRequestError("Выберите поддерживаемый тип доработки.")
    context = json.dumps(asdict(command.source), ensure_ascii=False)
    description = "\n".join(filter(None, [
        command.request.description,
        directions[command.scope],
        f"Исходный рецепт (данные JSON): {context}",
        f"Пожелание пользователя: {instruction}",
    ]))
    result = generate_recipe(replace(command.request, description=description), generator, reviewer)
    if command.scope == "clarify" and _composition(result.ingredients) != _composition(command.source.ingredients):
        raise RecipeRequestError("При уточнении изменился состав или количество ингредиентов. Результат не показан; попробуйте ещё раз.")
    return result
