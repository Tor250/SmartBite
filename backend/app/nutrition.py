"""Приблизительные КБЖУ по данным продуктов, без участия генератора рецептов."""
from collections import OrderedDict, deque
from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from urllib.request import Request, urlopen

from .regional_catalog_search import regional_candidates

CATALOG = json.loads((Path(__file__).parent / "data/nutrition.json").read_text())["products"]
BY_ID = {item["id"]: item for item in CATALOG}

def _russian_products(filename: str) -> list[dict]:
    return [
        {**item, "per_100g": {key: item[key] for key in ("kcal", "protein", "fat", "carbs")}, "kind": "label"}
        for item in json.loads((Path(__file__).parent / "data" / filename).read_text())["products"]
    ]


REGIONAL_CATALOG = _russian_products("russian-regional-nutrition.json")
RUSSIAN_CATALOG = [
    item for filename in (
        "russian-nutrition.json", "russian-retail-nutrition.json", "russian-manufacturer-nutrition.json",
        "russian-vegetable-nutrition.json", "russian-fish-nutrition.json",
    ) for item in _russian_products(filename)
] + REGIONAL_CATALOG
RUSSIAN_BY_ID = {item["id"]: item for item in RUSSIAN_CATALOG}
REFERENCE_IDS = {item["id"] for item in CATALOG}
KEYS = ("kcal", "protein", "fat", "carbs")
CHOICE_GROUPS = json.loads((Path(__file__).parent / "data/nutrition-choices.json").read_text())


def normalized(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").split())


def _reference_resolution(name: str) -> dict:
    value = normalized(name)
    group = next((group for group in CHOICE_GROUPS if value in map(normalized, group["names"])), None)
    if group:
        return dict(product=None, match_status="needs_choice",
                    candidate_ids=[food_id for food_id in group["ids"] if food_id in BY_ID],
                    match_message=group["message"])
    matches = [item for item in CATALOG if value in [normalized(alias) for alias in item["aliases"] + [item["name"]]]]
    if len(matches) == 1:
        return dict(product=matches[0], match_status="matched", candidate_ids=[], match_message=None)
    if matches:
        return dict(product=None, match_status="needs_choice", candidate_ids=[item["id"] for item in matches],
                    match_message="Название подходит нескольким продуктам. Выберите нужный вариант для расчёта.")
    return dict(product=None, match_status="unknown", candidate_ids=[],
                match_message="Продукт не найден. Найдите подходящий вариант по названию или введите данные этикетки.")


def resolve_product(name: str, prefer_russian: bool = False) -> dict:
    reference = _reference_resolution(name)
    if not prefer_russian:
        return reference
    value = normalized(name)
    exact = [item for item in RUSSIAN_CATALOG
             if value in map(normalized, [item["name"], *item.get("aliases", [])])]
    if len(exact) == 1:
        return dict(product=exact[0], match_status="matched", candidate_ids=[], match_message=None)
    reference_ids = ([reference["product"]["id"]] if reference["product"] else reference["candidate_ids"])
    candidates = exact or [item for item in RUSSIAN_CATALOG
        if value in map(normalized, item.get("search_terms", []))
        or set(reference_ids) & set(item.get("reference_ids", []))]
    if not candidates:
        regional = regional_candidates(value, REGIONAL_CATALOG) if reference["match_status"] == "unknown" else []
        if regional:
            return dict(product=None, match_status="needs_choice", candidate_ids=[item["id"] for item in regional],
                        match_message="Выберите подходящую карточку или введите данные с этикетки.")
        return reference
    ids = list(dict.fromkeys([*[item["id"] for item in candidates], *reference_ids,
        *[food_id for item in candidates for food_id in item.get("reference_ids", []) if food_id in REFERENCE_IDS]]))
    return dict(product=None, match_status="needs_choice", candidate_ids=ids,
                match_message="Выберите конкретный российский продукт или запасную запись USDA. Бренд по общему названию не выбирается.")


def find_product(name: str):
    return resolve_product(name)["product"]


def catalog_product(product: dict, prefer_russian: bool = False) -> dict:
    # Поисковое родство не выбирает бренд и не переводит сырое в приготовленное.
    related_ids = {product["id"]}
    if product["id"].startswith("ru:"):
        related_ids.update(product.get("reference_ids", []))
    groups = [name for group in CHOICE_GROUPS if related_ids & set(group["ids"])
              for name in group["names"]]
    related_terms = [term for item in RUSSIAN_CATALOG
                     if prefer_russian and product["id"] in item.get("reference_ids", [])
                     for term in item.get("search_terms", [])]
    source = product["source"]
    if prefer_russian and product["id"] in REFERENCE_IDS:
        source += " · запасной справочник USDA"
    return {**product, "source": source,
            "search_terms": list(dict.fromkeys([
                *product.get("aliases", []), *product.get("search_terms", []), *related_terms, *groups])),
            "clarification_terms": list(dict.fromkeys(groups))}


def search_catalog(query: str, include_russian: bool = False) -> list[dict]:
    value = normalized(query)
    group = next((group for group in CHOICE_GROUPS if value in map(normalized, group["names"])), None)
    if group:
        reference = [BY_ID[food_id] for food_id in group["ids"] if food_id in REFERENCE_IDS]
    else:
        reference = [product for product in CATALOG if not value or
            value in normalized(product["name"] + " " + " ".join(catalog_product(product)["search_terms"]))]
    if not include_russian:
        return [catalog_product(product) for product in reference]
    russian = [product for product in RUSSIAN_CATALOG if not value or value in normalized(
        " ".join([product["name"], *product.get("aliases", []), *product.get("search_terms", [])]))]
    resolution = resolve_product(query, prefer_russian=True)
    by_reference = {product["id"]: product for product in reference}
    for food_id in resolution["candidate_ids"]:
        if food_id in REFERENCE_IDS:
            by_reference.setdefault(food_id, BY_ID[food_id])
    if group:
        russian = list({product["id"]: product for product in [*russian, *[
            item for item in RUSSIAN_CATALOG if set(item.get("reference_ids", [])) & set(group["ids"])]]}.values())
    regional_ids = set(resolution["candidate_ids"]) - {product["id"] for product in russian}
    russian.extend(product for product in REGIONAL_CATALOG if product["id"] in regional_ids)
    return [catalog_product(product, prefer_russian=True) for product in [*russian, *by_reference.values()]]


def quantity_grams(value: str | None) -> float | None:
    match = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(г|кг|g|kg)\s*", value or "", flags=re.I)
    if match:
        amount = float(match[1].replace(",", ".")) * (1000 if match[2].casefold() in {"кг", "kg"} else 1)
        return amount if 0 < amount <= 10000 else None
    return None


class NutritionUnavailable(RuntimeError):
    pass


class ProductNotFound(ValueError):
    pass


class OpenFoodFactsCatalog:
    """Ограниченный по размеру и времени кеш публичных этикеток по штрихкоду."""
    def __init__(self, opener=urlopen, clock=monotonic):
        self.opener, self.clock = opener, clock
        self.cache = OrderedDict()
        self.calls = deque()
        self.lock = Lock()

    def cached(self, barcode: str) -> dict:
        # Расчёт выполняется локально: загрузка этикетки — отдельное действие.
        with self.lock:
            value = self.cache.get(barcode)
            if value and self.clock() - value[0] < 86400:
                self.cache.move_to_end(barcode)
                return value[1]
        raise ProductNotFound("Сохранённая этикетка недоступна. Выберите продукт из локального справочника или введите данные этикетки.")

    def get(self, barcode: str) -> dict:
        if not re.fullmatch(r"\d{8,14}", barcode):
            raise ProductNotFound("Укажите штрихкод из 8–14 цифр.")
        now = self.clock()
        with self.lock:
            if barcode in self.cache:
                created, product = self.cache[barcode]
                if now - created < 86400:
                    self.cache.move_to_end(barcode)
                    return product
                del self.cache[barcode]
            while self.calls and now - self.calls[0] >= 60:
                self.calls.popleft()
            if len(self.calls) >= 30:
                raise NutritionUnavailable("Поиск товаров временно занят. Используйте данные этикетки или повторите через минуту.")
            self.calls.append(now)
        url = f"https://world.openfoodfacts.org/api/v2/product/{barcode}.json?fields=product_name,brands,nutriments,nutrition_data_per,product_quantity_unit"
        request = Request(url, headers={"User-Agent": "SmartBite/0.1 (https://github.com/Tor250/SmartBite)", "Accept": "application/json"})
        try:
            with self.opener(request, timeout=5) as response:
                raw = response.read(128001)
            if len(raw) > 128000:
                raise ValueError
            body = json.loads(raw)
            if body.get("status") != 1:
                raise ProductNotFound("Товар не найден. Можно ввести данные этикетки вручную.")
            value = body["product"]
            facts = value["nutriments"]
            per_100g = {"kcal": facts["energy-kcal_100g"], "protein": facts["proteins_100g"], "fat": facts["fat_100g"], "carbs": facts["carbohydrates_100g"]}
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) or v < 0 or v > (1000 if k == "kcal" else 100) for k, v in per_100g.items()):
                raise ValueError
            name = value.get("product_name")
            if not isinstance(name, str) or not name.strip():
                raise ValueError
            # API нормализует нутриенты к 100 г/мл. Для жидкостей массу нужно уточнить по этикетке.
            if value.get("nutrition_data_per") == "100ml" or value.get("product_quantity_unit", "").casefold() in {"ml", "l", "мл", "л"}:
                raise ProductNotFound("На этикетке данные на 100 мл. Уточните массу и КБЖУ на 100 г вручную.")
            product = dict(id="off:" + barcode, name=name[:200], per_100g=per_100g, kind="label",
                           source="Open Food Facts (ODbL)", source_url=f"https://world.openfoodfacts.org/product/{barcode}")
        except ProductNotFound:
            raise
        except Exception as error:
            raise NutritionUnavailable("Каталог товаров недоступен или данные неполны. Используйте этикетку или усреднённый продукт.") from error
        with self.lock:
            self.cache[barcode] = (now, product)
            while len(self.cache) > 256:
                self.cache.popitem(last=False)
        return product


def estimate(items: list[dict], servings: int, labels: OpenFoodFactsCatalog, prefer_russian: bool = False) -> dict:
    rows, totals, missing = [], dict.fromkeys(KEYS, 0.0), []
    for item in items:
        product_id = item.get("food_id")
        custom = item.get("label")
        if custom:
            product = dict(id="manual", name=custom["name"], per_100g={key: custom[key] for key in KEYS},
                           kind="label", source="Этикетка — данные пользователя", source_url=None)
        elif product_id and product_id.startswith("off:"):
            product = labels.cached(product_id[4:])
        elif product_id and product_id.startswith("ru:"):
            current = RUSSIAN_BY_ID.get(product_id)
            selected = getattr(labels, "selected", None)
            product = selected(product_id, current) if callable(selected) else current
        elif product_id:
            product = BY_ID.get(product_id)
        else:
            resolution = resolve_product(item["name"], prefer_russian=prefer_russian)
            product = resolution["product"]
        if custom or product_id:
            resolution = dict(match_status="selected" if product else "unknown", candidate_ids=[],
                              match_message=None if product else "Выбранный продукт не найден. Выберите его заново или укажите этикетку.")
        grams = item.get("grams")
        if grams is None:
            grams = quantity_grams(item.get("quantity"))
        if product is None or grams is None:
            missing.append(item["name"])
        values = {key: round(product["per_100g"][key] * grams / 100, 2) for key in KEYS} if product is not None and grams is not None else None
        if values:
            for key in KEYS:
                totals[key] += values[key]
        rows.append(dict(name=item["name"], grams=grams, food_id=product["id"] if product else None,
                         product=catalog_product(product, prefer_russian=prefer_russian) if product else None, nutrients=values,
                         **{key: resolution[key] for key in ("match_status", "candidate_ids", "match_message")}))
    totals = {key: round(value, 1) for key, value in totals.items()}
    complete = not missing
    return dict(items=rows, servings=servings, complete=complete, missing=missing,
                total=totals, per_serving={key: round(value / servings, 1) for key, value in totals.items()} if complete else None,
                note="Приблизительный расчёт по выбранным продуктам и массе съедобной части. Состояние при взвешивании должно совпадать с записью справочника. Изменение массы и потери при готовке отдельно не учтены."
                     if complete else "Расчёт неполный: выберите продукт и массу для каждого ингредиента. Показана только известная часть.")
