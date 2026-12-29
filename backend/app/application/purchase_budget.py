"""Разовый предел затрат на докупку. Цены указаны за целые упаковки, в копейках."""
from dataclasses import asdict, dataclass
import json
import re

from ..cooking_water import is_plain_water
from ..generator import RecipeIngredient


class BudgetError(ValueError):
    pass


@dataclass(frozen=True)
class Offer:
    name: str
    size: int
    unit: str
    price_kopecks: int


@dataclass(frozen=True)
class Budget:
    max_kopecks: int
    offers: tuple[Offer, ...]


def _key(text: str) -> str:
    # Не склеиваем разные сорта, жирность, состояния и товарные названия.
    return " ".join(text.casefold().split())


def budget_hint(budget: Budget, mode: str) -> str:
    if mode != "preferences" or type(budget.max_kopecks) is not int or not 1 <= budget.max_kopecks <= 100_000_000:
        raise BudgetError("Лимит докупки доступен в режиме «По настроению». Проверьте сумму.")
    if not 1 <= len(budget.offers) <= 12:
        raise BudgetError("Добавьте от одной до двенадцати цен на упаковки.")
    seen = set()
    for offer in budget.offers:
        name = _key(offer.name)
        if (not re.fullmatch(r"[а-яёa-z][а-яёa-z0-9 .%,-]{0,59}", name) or is_plain_water(name)
                or name in seen or offer.unit not in ("г", "мл", "шт")
                or type(offer.size) is not int or not 1 <= offer.size <= 100_000
                or type(offer.price_kopecks) is not int or not 1 <= offer.price_kopecks <= 100_000_000):
            raise BudgetError("Проверьте названия без повторов, цены и размеры упаковок. Воду можно не указывать.")
        seen.add(name)
    return (
        "\nУсловие докупки: используй только домашние продукты, обычную воду и подходящие позиции "
        "из списка цен. Это возможные покупки, не исходный запас. Исключения имеют приоритет. "
        "Для покупок сохрани точные названия и укажи количество числом в г, мл или шт. "
        "Учитывай полную стоимость целых упаковок size в единицах unit по цене price_kopecks "
        "в копейках. Уложись в max_kopecks. Не пиши цены в рецепте. Данные: "
        + json.dumps(asdict(budget), ensure_ascii=False)
    )


def _quantity(text: str | None, unit: str) -> int:
    match = re.fullmatch(r"([0-9]{1,6})(?:[.,]([0-9]{1,3}))?\s*(кг|г|л|мл|шт\.?)", (text or "").strip().casefold())
    if match:
        raw = match[3].rstrip(".")
        amount = int(match[1] + (match[2] or "").ljust(3, "0"))
        if amount > 0 and {"кг": "г", "л": "мл"}.get(raw, raw) == unit:
            return amount * (1000 if raw != unit else 1)
    raise BudgetError("Не удалось сопоставить количество с упаковкой. Уточните единицы или повторите подбор.")


def purchase_cost(budget: Budget, ingredients: list[RecipeIngredient], at_home: list[str]) -> tuple[int, set[str]]:
    prices = {_key(offer.name): offer for offer in budget.offers}
    home = {_key(name) for name in at_home}
    amounts: dict[str, int] = {}
    for item in ingredients:
        key = _key(item.name)
        if is_plain_water(item.name) or (key in home and key not in prices):
            continue
        if key not in prices:
            raise BudgetError("У блюда есть продукт без цены. Уточните названия или повторите подбор с тем же лимитом.")
        amounts[key] = amounts.get(key, 0) + _quantity(item.quantity, prices[key].unit)
    total = 0
    for key, amount in amounts.items():
        pack = prices[key].size * 1000
        total += (amount + pack - 1) // pack * prices[key].price_kopecks
    if total > budget.max_kopecks:
        raise BudgetError("Стоимость целых упаковок превышает лимит. Измените список покупок или повторите подбор.")
    return total, {item.name for item in ingredients if _key(item.name) in amounts}
