"""Общая JSON Schema черновика рецепта для адаптеров генерации."""

RECIPE_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["recipe", "rejected"]},
        "title": {"type": "string"},
        "preparation_time_minutes": {"type": ["integer", "null"]},
        "estimated_difficulty": {"type": ["integer", "null"], "minimum": 1, "maximum": 5},
        "source_products": {"type": "array", "items": {"type": "string"}, "maxItems": 40},
        "ingredients": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "quantity": {"type": "string"},
                },
                "required": ["name", "quantity"],
            },
        },
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "instruction": {"type": "string"},
                    "duration_minutes": {"type": ["integer", "null"]},
                },
                "required": ["instruction", "duration_minutes"],
            },
        },
        "missing_products": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "title", "preparation_time_minutes", "estimated_difficulty", "source_products", "ingredients", "steps", "missing_products"],
}
