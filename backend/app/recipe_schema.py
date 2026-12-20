"""Общая JSON Schema и инструкция формата для адаптеров генерации рецептов."""

MIN_RECIPE_MINUTES = 1
MAX_RECIPE_MINUTES = 1440
RECIPE_STRING_LIMITS = {
    "title": 200, "ingredient_name": 100, "quantity": 40,
    "instruction": 500, "product_name": 100,
}
RECIPE_ARRAY_LIMITS = {
    "ingredients": 40, "steps": 12, "source_products": 40, "missing_products": 40,
}
QUANTITY_EXAMPLES = (
    "100 г", "1 шт.", "0,5 кг", "1/2 стакана", "1–2 ст. л.", "½ ч. л.", "по вкусу",
)
QUANTITY_FORMAT_INSTRUCTION = (
    f"quantity — строка до {RECIPE_STRING_LIMITS['quantity']} символов: число и единица "
    "или ровно «по вкусу». Число: целое, десятичное с точкой или запятой, дробь вида 1/2 "
    "либо ½, ¼, ¾; допустим диапазон двух чисел через - или –. "
    "Используй единицы: мг, кг, г, мл, л, шт., стакан/стакана/стаканов, ст. л., ч. л., "
    "зубчик/зубчика/зубчиков, головка/головки, пучок/пучка, щепотка/щепотки. "
    "Примеры допустимых quantity: " + "; ".join(QUANTITY_EXAMPLES) + ". "
    "Не пиши «100 гр.», «1 пакет», названия продуктов или пояснения внутри quantity."
)
RECIPE_OUTPUT_INSTRUCTION = (
    f"Ограничения JSON: preparation_time_minutes и duration_minutes — целое от "
    f"{MIN_RECIPE_MINUTES} до {MAX_RECIPE_MINUTES} либо null; для действия без оценки "
    "времени укажи null, не 0. При status=recipe название и текстовые поля должны быть "
    "непустыми после удаления пробелов по краям. "
    f"title — до {RECIPE_STRING_LIMITS['title']} символов; "
    f"name ингредиента — до {RECIPE_STRING_LIMITS['ingredient_name']} символов; "
    f"instruction шага — до {RECIPE_STRING_LIMITS['instruction']} символов; "
    f"каждое название в source_products и missing_products — до "
    f"{RECIPE_STRING_LIMITS['product_name']} символов. "
    f"При status=recipe ingredients содержит 1–{RECIPE_ARRAY_LIMITS['ingredients']} позиций, "
    f"steps — 1–{RECIPE_ARRAY_LIMITS['steps']}. "
    f"В source_products не больше {RECIPE_ARRAY_LIMITS['source_products']} названий, "
    f"в missing_products — не больше {RECIPE_ARRAY_LIMITS['missing_products']}. "
    "При status=rejected сохрани пустые title и массивы, время и сложность — null. "
    + QUANTITY_FORMAT_INSTRUCTION
)

# Ограничения строк и количества повторены в описаниях и промпте: серверный
# парсер проверяет их независимо от возможностей поставщика.
RECIPE_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["recipe", "rejected"]},
        "title": {
            "type": "string",
            "description": f"При recipe непустое название до {RECIPE_STRING_LIMITS['title']} символов; при rejected пустая строка.",
        },
        "preparation_time_minutes": {
            "type": ["integer", "null"], "minimum": MIN_RECIPE_MINUTES, "maximum": MAX_RECIPE_MINUTES,
            "description": "Примерное время приготовления в минутах либо null, если оценка неизвестна; не 0.",
        },
        "estimated_difficulty": {"type": ["integer", "null"], "minimum": 1, "maximum": 5},
        "source_products": {
            "type": "array", "maxItems": RECIPE_ARRAY_LIMITS["source_products"],
            "items": {
                "type": "string",
                "description": f"Непустое исходное название до {RECIPE_STRING_LIMITS['product_name']} символов.",
            },
        },
        "ingredients": {
            "type": "array", "maxItems": RECIPE_ARRAY_LIMITS["ingredients"],
            "description": "При recipe хотя бы один ингредиент; при rejected пустой массив.",
            "items": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": f"Непустое название ингредиента до {RECIPE_STRING_LIMITS['ingredient_name']} символов.",
                    },
                    "quantity": {"type": "string", "description": QUANTITY_FORMAT_INSTRUCTION},
                },
                "required": ["name", "quantity"],
            },
        },
        "steps": {
            "type": "array", "maxItems": RECIPE_ARRAY_LIMITS["steps"],
            "description": "При recipe хотя бы один шаг; при rejected пустой массив.",
            "items": {
                "type": "object",
                "properties": {
                    "instruction": {
                        "type": "string",
                        "description": f"Непустое описание действия до {RECIPE_STRING_LIMITS['instruction']} символов.",
                    },
                    "duration_minutes": {
                        "type": ["integer", "null"], "minimum": MIN_RECIPE_MINUTES, "maximum": MAX_RECIPE_MINUTES,
                        "description": "Примерное время шага в минутах либо null, если оценка неизвестна; не 0.",
                    },
                },
                "required": ["instruction", "duration_minutes"],
            },
        },
        "missing_products": {
            "type": "array", "maxItems": RECIPE_ARRAY_LIMITS["missing_products"],
            "items": {
                "type": "string",
                "description": f"Непустое название недостающего продукта до {RECIPE_STRING_LIMITS['product_name']} символов.",
            },
        },
    },
    "required": ["status", "title", "preparation_time_minutes", "estimated_difficulty", "source_products", "ingredients", "steps", "missing_products"],
}
