from dataclasses import dataclass, replace
import json
from ..recipe_review import RecipeReviewer, ReviewRejected

from ..generator import (
    IngredientCorrection, RecipeDraft, RecipeGenerator, RecipeIngredient, RecipeStep,
    RecipeGenerationError, is_valid_quantity, recipe_call,
)
from ..product_source import interpreted_products
from .purchase_budget import Budget, BudgetError, budget_hint, purchase_cost
from ..cooking_water import is_plain_water, unlisted_water_use
from ..food_catalog import SHORT_NAMES
from ..food_terms import NUTS
from ..safety import (
    canonical_name,
    check_ingredients,
    check_exclusions,
    preferred_stock,
    resolve_exclusions,
    suggested_ingredients,
    mentioned_known_ingredients,
    normalize_ingredient_name,
)


class RecipeRequestError(ValueError):
    """Запрос неполон или полученный рецепт не прошёл проверку."""

    def __init__(self, message, *, reason_code="invalid_input"):
        super().__init__(message)
        self.reason_code = reason_code


class IngredientMismatch(RecipeRequestError):
    """Только расхождение состава после остальных обязательных проверок."""

    def __init__(self, correction: IngredientCorrection):
        self.correction = correction
        names = sorted((*correction.include, *correction.remove))
        super().__init__(
            "В названии или шагах упомянут продукт, которого нет в списке ингредиентов: "
            + ", ".join(names) + ".", reason_code="ingredient_consistency",
        )


class RecipeSafetyCheckError(RuntimeError):
    """Проверка завершилась с ошибкой; рецепт нельзя показывать."""


def requested_difficulty_range(difficulty, minimum=None, maximum=None):
    """Проверяет диапазон шкалы 1 легко — 5 сложно и совместимость старого поля."""
    if (minimum is None) != (maximum is None):
        raise RecipeRequestError("Укажите обе границы сложности.")
    if minimum is not None:
        if type(minimum) is not int or type(maximum) is not int or not 1 <= minimum <= maximum <= 5:
            raise RecipeRequestError("Диапазон сложности должен быть от 1 до 5, нижняя граница не больше верхней.")
        if difficulty is not None and (type(difficulty) is not int or minimum != maximum or minimum != 6 - difficulty):
            raise RecipeRequestError("Одиночная сложность не соответствует диапазону.")
        return minimum, maximum
    if difficulty is not None:
        if type(difficulty) is not int or not 1 <= difficulty <= 5:
            raise RecipeRequestError("Уровень сложности должен быть от 1 до 5.")
        return 6 - difficulty, 6 - difficulty
    return None, None


@dataclass(frozen=True)
class GenerateRecipeCommand:
    mode: str
    products: list[str]
    description: str | None
    preferences: list[str]
    exclusions: list[str]
    difficulty: int | None = None
    equipment: list[str] | None = None
    request_context: str | None = None
    ai_review_enabled: bool = False
    health_context: list[str] | None = None
    provider: str = "default"
    difficulty_min: int | None = None
    difficulty_max: int | None = None
    products_text: str | None = None
    use_first: tuple[str, ...] = ()
    max_minutes: int | None = None
    purchase_budget: Budget | None = None


@dataclass(frozen=True)
class GeneratedRecipe:
    title: str
    ingredients: list[RecipeIngredient]
    preparation_time_minutes: int | None
    steps: list[RecipeStep]
    missing_products: list[str]
    difficulty: int | None = None
    equipment: list[str] | None = None
    request_context: str | None = None
    review_status: str = "not_requested"
    estimated_difficulty: int | None = None
    difficulty_min: int | None = None
    difficulty_max: int | None = None
    input_products: list[str] | None = None
    purchase_kopecks: int | None = None


def _checked_draft(draft: RecipeDraft, command: GenerateRecipeCommand,
                   inventory: set[str]) -> tuple[list[RecipeIngredient], list[RecipeStep]]:
    """Один и тот же контроль первичного и исправленного варианта."""
    if not draft.title.strip() or not draft.steps:
        raise RecipeRequestError("Генератор вернул неполный рецепт.", reason_code="response_structure")
    if draft.preparation_time_minutes is not None and (
        isinstance(draft.preparation_time_minutes, bool)
        or not isinstance(draft.preparation_time_minutes, int)
        or not 1 <= draft.preparation_time_minutes <= 1440
    ):
        raise RecipeRequestError("Генератор вернул некорректное время приготовления.", reason_code="response_structure")
    if draft.estimated_difficulty is not None and (
        isinstance(draft.estimated_difficulty, bool)
        or not isinstance(draft.estimated_difficulty, int)
        or not 1 <= draft.estimated_difficulty <= 5
    ):
        raise RecipeRequestError("Генератор вернул некорректную оценку сложности.", reason_code="response_structure")
    ingredients = [
        RecipeIngredient(name=item.name.strip(), quantity=item.quantity.strip() if item.quantity else None)
        for item in draft.ingredients
    ]
    if not ingredients or any(not item.name for item in ingredients):
        raise RecipeRequestError("Генератор вернул неполный список ингредиентов.", reason_code="response_structure")
    if any(item.quantity is not None and not is_valid_quantity(item.quantity) for item in ingredients):
        raise RecipeRequestError("Не удалось проверить количество одного из ингредиентов.", reason_code="invalid_quantity")
    steps = [item for item in draft.steps if isinstance(item, RecipeStep)]
    if len(steps) != len(draft.steps) or any(not item.instruction.strip() for item in steps):
        raise RecipeRequestError("Генератор вернул некорректные шаги рецепта.", reason_code="response_structure")
    if any(
        item.duration_minutes is not None
        and (
            isinstance(item.duration_minutes, bool)
            or not isinstance(item.duration_minutes, int)
            or not 1 <= item.duration_minutes <= 1440
        )
        for item in steps
    ):
        raise RecipeRequestError("Генератор вернул некорректное время шага.", reason_code="response_structure")

    try:
        result = check_ingredients([item.name for item in ingredients], command.exclusions,
                                   (draft.title, *(step.instruction for step in steps)))
    except Exception as error:
        raise RecipeSafetyCheckError(
            "Не удалось проверить ингредиенты. Рецепт не показан; попробуйте ещё раз."
        ) from error
    if result.allowed is not True:
        raise RecipeRequestError(result.reason or "Рецепт не прошёл проверку.",
                                 reason_code=result.reason_code or "excluded_ingredient")
    listed_ingredients = {
        canonical_name(item.name) or normalize_ingredient_name(item.name)
        for item in ingredients
    }
    # Для согласованности шагов учитываем явные словарные фразы внутри уже
    # перечисленных названий. Проверки исключений, запасов и количеств не меняются.
    listed_mentions = listed_ingredients | set().union(
        *(mentioned_known_ingredients(item.name) for item in ingredients)
    )
    if "греческий йогурт" in listed_mentions:
        listed_mentions.add("йогурт")
    # Короткое название в шаге может ссылаться на уже перечисленные овощи.
    # Это не разрешает менять состояние продукта в запасе или списке ингредиентов.
    for specific, generic in {
        "консервированная кукуруза": "кукуруза",
        "консервированный горошек": "зелёный горошек",
        "замороженный горошек": "зелёный горошек",
    }.items():
        if specific in listed_mentions:
            listed_mentions.add(generic)
    unlisted_mentions = mentioned_known_ingredients(
        " ".join([draft.title, *(step.instruction for step in steps)])
    ) - listed_mentions
    for generic, specific in {
        **SHORT_NAMES,
        "хлеб": {"ржаной хлеб"}, "орехи": NUTS,
    }.items():
        if listed_mentions & specific:
            unlisted_mentions.discard(generic)
    if "вода" in unlisted_mentions:
        water_use = unlisted_water_use(draft.title, [step.instruction for step in steps])
        if water_use is not None:
            unlisted_mentions.discard("вода")
        if water_use == "ingredient":
            # Шаг уже проверен на исключения; количество не восстанавливаем из текста.
            ingredients.append(RecipeIngredient(name="вода", quantity=None))
    if command.mode == "from_products":
        outside_inventory = [
            item.name
            for item in ingredients
            if not is_plain_water(item.name)
            and (canonical_name(item.name) or normalize_ingredient_name(item.name)) not in inventory
        ]
        if outside_inventory:
            raise RecipeRequestError("В рецепте появились продукты, которых нет в вашем списке.", reason_code="inventory_mismatch")
    if unlisted_mentions:
        unavailable = (unlisted_mentions - inventory - {"вода"}
                       if command.mode == "from_products" else set())
        raise IngredientMismatch(IngredientCorrection(
            include=tuple(sorted(unlisted_mentions - unavailable)), remove=tuple(sorted(unavailable)),
        ))
    return ingredients, steps


def _product_key(value: str) -> str:
    # Не приравниваем «рис (сухой)» к «рису» после удаления скобок.
    if "(" in value or ")" in value:
        return " ".join(value.casefold().replace("ё", "е").split())
    return canonical_name(value) or normalize_ingredient_name(value)


def _require_priorities(command: GenerateRecipeCommand, products: list[str], raw: str | None) -> list[str]:
    requested = command.use_first
    if not requested:
        return []
    if command.mode != "from_products" or len(requested) > 5:
        raise RecipeRequestError("Выберите до пяти продуктов из домашних запасов.")
    selected = [item.strip() for item in requested]
    if any(not _product_key(item) or len(item) > 100 or is_plain_water(item) for item in selected):
        raise RecipeRequestError("Укажите конкретные продукты, которые нужно использовать, кроме воды.")
    if raw:
        try:
            interpreted_products(raw, selected)
        except ValueError as error:
            raise RecipeRequestError("Выберите приоритетные продукты из вашего списка.") from error
    elif not set(map(_product_key, selected)) <= set(map(_product_key, products)):
        raise RecipeRequestError("Выберите приоритетные продукты из вашего списка.")
    check = check_ingredients(selected, command.exclusions)
    if not check.allowed:
        raise RecipeRequestError("Не удалось совместить обязательные продукты с ограничениями. Проверьте ваш выбор.",
                                 reason_code=check.reason_code or "excluded_ingredient")
    return selected


def _check_limits(command: GenerateRecipeCommand, products: list[str], selected: list[str],
                  ingredients: list[RecipeIngredient], draft: RecipeDraft) -> None:
    if selected:
        used = {_product_key(item.name) for item in ingredients}
        inventory = {_product_key(item) for item in products}
        if not set(map(_product_key, selected)) <= used & inventory:
            raise RecipeRequestError("Не все выбранные продукты вошли в состав. Уточните названия или повторите подбор.")
    if command.max_minutes is not None:
        total = draft.preparation_time_minutes
        if total is None or total > command.max_minutes or any(
            (step.duration_minutes or 0) > command.max_minutes for step in draft.steps
        ):
            raise RecipeRequestError("Не удалось подобрать блюдо за указанное время. Увеличьте лимит или повторите подбор.")


def generate_recipe(command: GenerateRecipeCommand, generator: RecipeGenerator, reviewer: RecipeReviewer | None = None) -> GeneratedRecipe:
    products = [item.strip() for item in command.products if item.strip()]
    products_text = command.products_text.strip() if command.products_text else None
    if products_text and (products or len(products_text) > 4000):
        raise RecipeRequestError("Укажите либо список продуктов, либо исходный текст длиной до 4000 символов.")
    preferences = [item.strip() for item in command.preferences if item.strip()]
    description_parts = [command.description.strip()] if command.description and command.description.strip() else []
    minimum, maximum = requested_difficulty_range(command.difficulty, command.difficulty_min, command.difficulty_max)
    if command.difficulty_min is not None:
        labels = {1: "легко", 2: "скорее легко", 3: "средне", 4: "скорее сложно", 5: "сложно"}
        description_parts.append(f"Желаемая сложность готовки: от {labels[minimum]} до {labels[maximum]} "
                                 f"({minimum}–{maximum} из 5, где 1 — легко, 5 — сложно).")
    elif command.difficulty is not None:
        difficulty_labels = {1: "сложно", 2: "скорее сложно", 3: "средне", 4: "скорее легко", 5: "легко"}
        if isinstance(command.difficulty, bool) or command.difficulty not in difficulty_labels:
            raise RecipeRequestError("Уровень сложности должен быть от 1 до 5.")
        description_parts.append(
            f"Желаемая сложность готовки: {difficulty_labels[command.difficulty]} "
            f"({6 - command.difficulty} из 5, где 1 — легко, 5 — сложно)."
        )
    equipment = [item.strip() for item in (command.equipment or []) if item.strip()]
    if any(len(item) > 80 for item in equipment):
        raise RecipeRequestError("Название техники слишком длинное.")
    if equipment:
        description_parts.append(
            "Для этого рецепта пользователь выбрал способы и кухонные принадлежности: " + ", ".join(equipment)
            + ". Выбери подходящий вариант из списка; использовать все сразу не нужно. "
            "Не требуй другую специальную технику. Кастрюля или сковорода на плите подразумевает использование плиты. Формы, коврики и другая посуда уточняют приготовление и не являются приборами нагрева."
        )
    request_context = command.request_context.strip() if command.request_context else None
    if request_context:
        description_parts.append("Дополнительный контекст пользователя: " + request_context)
    description = "\n".join(description_parts) or None

    if command.mode == "from_products" and not products and not products_text:
        raise RecipeRequestError("Укажите продукты, которые есть дома.")
    if command.mode == "preferences" and not (description or preferences):
        raise RecipeRequestError("Опишите пожелания или выберите предпочтения в профиле.")
    if command.mode not in {"from_products", "preferences"}:
        raise RecipeRequestError("Выберите поддерживаемый тип запроса.")

    supported = check_exclusions(command.exclusions)
    if not supported.allowed:
        raise RecipeRequestError(supported.reason, reason_code="unsupported_exclusion")
    rules = resolve_exclusions(command.exclusions)
    if rules.names:
        # Внешнему адаптеру нужны только продукты, без исходной фразы об аллергии.
        description = "\n".join(filter(None, [description,
            "Пищевые исключения: " + json.dumps(sorted(rules.blocked), ensure_ascii=False)
            + ". Не используй эти продукты; подбери допустимую альтернативу."]))
        if command.mode == "preferences":
            # Для свободного выбора сразу даём модели подходящие названия.
            # Запас в режиме «из продуктов» этим списком не дополняется.
            description += ("\nДля выбора новых продуктов предпочитай эти названия, "
                            "если они подходят запросу. Не считай их запасом пользователя. "
                            + json.dumps(suggested_ingredients(rules), ensure_ascii=False))
        elif choices := preferred_stock(products, products_text, rules):
            description += ("\nЕсли не хватает сведений о составе части продуктов, "
                            "постарайся приготовить из этих позиций исходного списка. "
                            "Сохрани весь исходный запас в source_products. "
                            + json.dumps(choices, ensure_ascii=False))

    selected = _require_priorities(command, products, products_text)
    if selected:
        description = (description or "") + "\nОбязательно включи в ингредиенты каждый из этих продуктов запаса: " + json.dumps(selected, ensure_ascii=False)
    if command.max_minutes is not None:
        if type(command.max_minutes) is not int or not 1 <= command.max_minutes <= 1440:
            raise RecipeRequestError("Укажите общее время от 1 до 1440 минут.")
        description = (description or "") + f"\nПодбери блюдо с общим временем до {command.max_minutes} минут включительно. Укажи preparation_time_minutes."

    if command.purchase_budget is not None:
        try:
            description = (description or "") + budget_hint(command.purchase_budget, command.mode)
        except BudgetError as error:
            raise RecipeRequestError(str(error)) from error

    with recipe_call(generator) as (active, correct):
        if products_text:
            generate_from_text = getattr(active, "generate_from_text", None)
            if not callable(generate_from_text):
                raise RecipeGenerationError("Генератор не поддерживает свободный ввод продуктов.")
            draft = generate_from_text(command.mode, products_text, preferences, description)
            try:
                products = interpreted_products(products_text, draft.source_products)
            except ValueError as error:
                raise RecipeRequestError("Не удалось подтвердить, как разобран список продуктов. Уточните названия или разделите их запятыми; запрос сохранён.", reason_code="source_parse_mismatch") from error
        else:
            draft = active.generate(command.mode, products, preferences, description)

        inventory = {
            canonical_name(item) or normalize_ingredient_name(item)
            for item in products
            if normalize_ingredient_name(item)
        }
        try:
            ingredients, steps = _checked_draft(draft, command, inventory)
        except IngredientMismatch as error:
            if correct is None or len(error.correction.include) + len(error.correction.remove) > 40:
                raise
            # Первый разбор запаса уже подтверждён. Не даём повторно разобрать
            # свободный ввод или считать новый список модели источником продуктов.
            revised = correct(command.mode, products, preferences, description, error.correction)
            if revised is None:
                raise
            if (products_text or revised.source_products is not None) and revised.source_products != products:
                raise RecipeRequestError(
                    "Не удалось подтвердить исходный список продуктов. Уточните названия и повторите подбор.",
                    reason_code="source_parse_mismatch",
                )
            draft = revised
            ingredients, steps = _checked_draft(draft, command, inventory)

    _check_limits(command, products, selected, ingredients, draft)
    cost = None
    purchased = set()
    if command.purchase_budget is not None:
        try:
            cost, purchased = purchase_cost(command.purchase_budget, ingredients, products)
        except BudgetError as error:
            raise RecipeRequestError(str(error)) from error
    candidate = GeneratedRecipe(
        purchase_kopecks=cost,
        input_products=products,
        title=draft.title.strip(),
        ingredients=ingredients,
        preparation_time_minutes=draft.preparation_time_minutes,
        steps=[RecipeStep(step.instruction.strip(), step.duration_minutes) for step in steps],
        missing_products=list(dict.fromkeys(
            item.name for item in ingredients
            if command.mode == "preferences" and not is_plain_water(item.name)
            and (item.name in purchased if command.purchase_budget is not None else
                 products and (canonical_name(item.name) or normalize_ingredient_name(item.name)) not in inventory)
        )),
        difficulty=command.difficulty,
        difficulty_min=command.difficulty_min, difficulty_max=command.difficulty_max,
        estimated_difficulty=draft.estimated_difficulty,
        equipment=equipment,
        request_context=request_context,
    )
    if command.ai_review_enabled:
        if reviewer is None:
            raise RecipeSafetyCheckError("Дополнительная ИИ-проверка не настроена. Рецепт не показан.")
        try:
            reviewer.check(candidate, exclusions=sorted(rules.blocked), preferences=preferences,
                           equipment=equipment, context=request_context, health_context=command.health_context or [])
        except ReviewRejected as error:
            raise RecipeRequestError(str(error), reason_code="review_rejected") from error
        except Exception as error:
            raise RecipeSafetyCheckError("Дополнительная проверка недоступна. Рецепт не показан; попробуйте ещё раз.") from error
    return replace(candidate, review_status="passed") if command.ai_review_enabled else candidate
