"""Одинаковые правила для фильтра по всей книге и подписей в выдаче."""
from typing import Literal, get_args

from sqlalchemy import false, func, or_, select

from .models import Recipe, RecipeTag


Tag = Literal["breakfast", "lunch", "dinner", "snack", "dessert", "baking", "quick", "airfryer", "again", "occasion"]
TAGS = get_args(Tag)
_PREFIXES = {
    "breakfast": ("завтрак", "сырники", "омлет", "каша", "глазунья", "яичница"),
    "lunch": ("обед", "суп", "борщ", "щи", "рассольник"),
    "dinner": ("ужин",),
    "snack": ("перекус", "сэндвич", "бутерброд", "тост", "закуска"),
    "dessert": ("десерт", "мусс", "желе", "мороженое", "торт"),
    "baking": ("пирог", "выпечка", "булочки", "кекс", "печенье", "торт"),
}


def automatic(tag: Tag):
    if tag == "quick":
        return Recipe.preparation_time_minutes.between(1, 20)
    if tag == "airfryer":
        return or_(Recipe.title.contains("в аэрогриле"), Recipe.title.contains("для аэрогриля"))
    if tag not in _PREFIXES:
        return false()
    # SQLite не меняет регистр кириллицы в LOWER. Сопоставляем целое первое слово.
    return or_(*(func.substr(func.trim(Recipe.title) + " ", 1, len(word) + 1).in_(
        [word + " ", word.capitalize() + " ", word.upper() + " "]
    ) for word in _PREFIXES[tag]))


def matches(tag: Tag):
    override = select(RecipeTag.enabled).where(
        RecipeTag.recipe_id == Recipe.id, RecipeTag.tag == tag,
    ).correlate(Recipe).scalar_subquery()
    return func.coalesce(override, automatic(tag), false())


def tags_for(db, owner_id, ids):
    if not ids:
        return {}
    query = select(Recipe.id, *(matches(tag) for tag in TAGS)).where(
        Recipe.user_id == owner_id, Recipe.id.in_(ids)
    )
    return {rid: [tag for tag, flag in zip(TAGS, flags) if flag] for rid, *flags in db.execute(query)}


def replace_tags(db, record, previous: list[Tag], chosen: list[Tag] | None) -> bool:
    """Вызывается под блокировкой рецепта; не перезаписываем изменения другой вкладки."""
    if set(previous) != set(tags_for(db, record.user_id, [record.id])[record.id]):
        return False
    if chosen is None:
        record.tag_rows.clear()
        return True
    suggested = db.execute(select(*(automatic(tag) for tag in TAGS)).where(Recipe.id == record.id)).one()
    states = {tag: tag in chosen for tag, flag in zip(TAGS, suggested) if (tag in chosen) != bool(flag)}
    existing = {row.tag: row for row in record.tag_rows}
    for key, row in existing.items():
        if key in states:
            row.enabled = states[key]
        else:
            record.tag_rows.remove(row)
    for key, active in states.items():
        if key not in existing:
            record.tag_rows.append(RecipeTag(tag=key, enabled=active))
    return True
