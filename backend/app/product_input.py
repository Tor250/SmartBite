"""Разбор введённого списка продуктов без внешней модели и выводов о безопасности."""
from dataclasses import dataclass
from functools import lru_cache
import re
import unicodedata

from .nutrition import CATALOG, CHOICE_GROUPS
from .safety import ALIASES


class ProductInputError(ValueError):
    pass


@dataclass(frozen=True)
class ParsedProducts:
    products: list[str]
    method: str


# Эти названия нужны только для границ ввода, не расширяют Safety-словарь.
_EXTRA_NAMES = (
    "зелень", "укроп", "петрушка", "кинза", "базилик", "чеснок",
    "черный перец", "перец черный молотый", "сладкий перец", "болгарский перец",
    "красный перец", "перец чили", "красный лук", "зеленый лук", "лук порей",
    "рисовая мука", "кукурузная мука", "кокосовое молоко", "соевое молоко",
    "овсяное молоко", "миндальное молоко", "растительное масло", "томатная паста",
    "соевый соус", "салат айсберг", "пекинская капуста", "белокочанная капуста",
    "краснокочанная капуста", "цветная капуста", "брюссельская капуста",
    "квашеная капуста", "брокколи", "кабачок", "кабачки", "баклажан", "баклажаны",
    "тыква", "свекла", "авокадо", "манго", "лимон", "лайм", "апельсин",
    "груша", "персик", "шампиньоны", "грибы", "фасоль", "зеленый горошек",
    "консервированный тунец", "тунец", "копченая паприка", "паприка",
)


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").split())


_NAMES = {
    _key(name)
    for name in [
        *_EXTRA_NAMES,
        *ALIASES,
        *(name for variants in ALIASES.values() for name in variants),
        *(name for food in CATALOG for name in [food["name"], *food["aliases"]]),
        *(name for group in CHOICE_GROUPS for name in group["names"]),
    ]
}
_MAX_WORDS = max(len(name.split()) for name in _NAMES)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and (value[0], value[-1]) in {('"', '"'), ("'", "'"), ("«", "»")}:
        return value[1:-1].strip()
    return value


def _result(items: list[str], method: str) -> ParsedProducts:
    if len(items) > 40:
        raise ProductInputError("Укажите не больше 40 продуктов за один запрос.")
    if any(len(item) > 100 for item in items):
        raise ProductInputError("Сократите название продукта до 100 символов. Разделяйте продукты запятыми или переносами строк.")
    return ParsedProducts(items, method)


def parse_products(value: str) -> ParsedProducts:
    """Сохраняет явно заданные границы; пробелы разбирает только при однозначном совпадении."""
    value = value.strip()
    if len(value) > 4000:
        raise ProductInputError("Сократите список продуктов до 4000 символов.")
    if not value:
        return ParsedProducts([], "empty")
    if re.search(r"[,;\r\n]", value):
        items = [_unquote(item) for item in re.split(r"[,;\r\n]+", value)]
        return _result([item for item in items if item], "separators")
    value = _unquote(value)
    words = value.split()
    if len(words) <= 1 or _key(value) in _NAMES:
        return _result([value] if value else [], "single")
    if len(words) > 80:
        raise ProductInputError("Разделите продукты запятыми или переносами строк: по одним пробелам список не удалось разобрать.")
    keys = [_key(word) for word in words]

    @lru_cache(maxsize=81)
    def segment(start: int) -> tuple[tuple[str, ...], ...]:
        if start == len(words):
            return ((),)
        solutions = []
        for end in range(start + 1, min(len(words), start + _MAX_WORDS) + 1):
            if " ".join(keys[start:end]) not in _NAMES:
                continue
            next_start = end
            if end < len(words) and keys[end] == "и":
                next_start += 1
                if next_start == len(words):
                    continue
            for tail in segment(next_start):
                solutions.append((" ".join(words[start:end]), *tail))
                if len(solutions) == 2:
                    return tuple(solutions)
        return tuple(solutions)

    solutions = segment(0)
    if len(solutions) != 1:
        raise ProductInputError("Не удалось однозначно разделить продукты. Добавьте запятые или переносы строк, например: куриная грудка, рис, сливочное масло.")
    return _result(list(solutions[0]), "dictionary")
