"""Ограниченные вкусовые сигналы для нового рецепта, без HTTP и хранилища."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
import unicodedata

from .safety import canonical_name

FEEDBACK_LIMIT = 10
RECENT_LIMIT = 20
_IGNORED = frozenset({"вода", "соль", "подсолнечное масло", "оливковое масло", "сливочное масло"})
# Точные формы для вкусового сигнала, без расширения словаря пищевых исключений.
_PREFERENCE_ALIASES = dict.fromkeys((
    "греческий йогурт", "йогурт греческий", "греческого йогурта", "греческим йогуртом",
), "греческий йогурт")


@dataclass(frozen=True)
class RecipeFeedback:
    title: str
    ingredients: tuple[str, ...] = ()
    liked: bool | None = None
    suitable: bool | None = None
    taste_score: int | None = None
    clarity_score: int | None = None


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").split())


def _titles(values: Sequence[str], limit: int = 3) -> list[str]:
    seen = set()
    result = []
    for value in values:
        title = " ".join(value.split())[:180]
        identity = _key(title)
        if identity and identity not in seen:
            seen.add(identity)
            result.append(title)
            if len(result) == limit:
                break
    return result


def _negative(record: RecipeFeedback) -> bool:
    return record.liked is False or (record.taste_score is not None and record.taste_score <= 2)


def _positive(record: RecipeFeedback) -> bool:
    return (record.suitable is not False and not _negative(record)
            and (record.liked is True or (record.taste_score or 0) >= 4))


def _ingredients(record: RecipeFeedback) -> tuple[str, ...]:
    # Неизвестное не угадываем; повтор строки внутри блюда не усиливает сигнал.
    known = {canonical_name(name) or _PREFERENCE_ALIASES.get(_key(name))
             for name in record.ingredients[:30]}
    return tuple(sorted(value for value in known if value and value not in _IGNORED))


def feedback_preferences(records: Sequence[RecipeFeedback], *, recent_titles: Sequence[str] = ()) -> list[str]:
    """Вход упорядочен от новых оценок к старым; результат не содержит ID или баллов."""
    records = records[:FEEDBACK_LIMIT]
    groups = (
        ("Ранее пользователю понравились рецепты: ", [row.title for row in records if _positive(row)], "."),
        ("Ранее пользователю не понравились рецепты: ", [row.title for row in records if _negative(row)], "."),
        ("Пользователь отметил как неподходящие рецепты: ", [row.title for row in records if row.suitable is False], "."),
        ("Ранее были непонятны инструкции в рецептах: ",
         [row.title for row in records if row.clarity_score is not None and row.clarity_score <= 2],
         ". Объясняй приготовление подробнее."),
    )
    result = [prefix + ", ".join(titles) + suffix for prefix, values, suffix in groups
              if (titles := _titles(values))]
    positive = Counter()
    first_seen = {}
    positive_combinations = set()
    seen_positive = set()
    negative = {}
    for row in records:
        signature = _ingredients(row)
        if _positive(row):
            positive_combinations.add(signature)
            identity = (_key(row.title), signature)
            if identity in seen_positive:
                continue
            seen_positive.add(identity)
            for name in signature:
                first_seen.setdefault(name, len(first_seen))
                positive[name] += 1
        elif _negative(row) and 2 <= len(signature) <= 4:
            negative.setdefault(signature, set()).add(_key(row.title))
    if positive:
        names = sorted(positive, key=lambda name: (-positive[name], first_seen[name]))[:4]
        result.append("В составе положительно оценённых блюд встречались: " + ", ".join(names)
                      + ". Это необязательный вкусовой ориентир; текущие пожелания важнее.")
    combinations = [items for items, titles in negative.items()
                    if len(titles) >= 2 and items not in positive_combinations][:2]
    if combinations:
        result.append("В нескольких низко оценённых блюдах повторялось сочетание: "
                      + "; ".join(" + ".join(items) for items in combinations)
                      + ". Причина оценки неизвестна: это мягкий сигнал, а не запрет ингредиентов.")
    recent = _titles(recent_titles[:RECENT_LIMIT], limit=5)
    if recent:
        result.append("Недавние подборы: " + ", ".join(recent)
                      + ". По возможности предложи другой рецепт, если это не противоречит текущему запросу.")
    return result
