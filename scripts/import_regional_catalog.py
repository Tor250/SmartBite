"""Собирает снимок региональных продуктов из проверенного локального манифеста."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "backend/app/data"
MANIFEST = ROOT / "scripts/data/regional-nutrition-manifest.json"
SNAPSHOT = DATA / "russian-regional-nutrition.json"
LEGACY_FILES = (
    "russian-nutrition.json", "russian-retail-nutrition.json",
    "russian-manufacturer-nutrition.json", "russian-vegetable-nutrition.json",
    "russian-fish-nutrition.json",
)
LIMITS = {"kcal": 1000, "protein": 100, "fat": 100, "carbs": 100}
STATES = {"chilled", "baked", "dry", "canned", "frozen", "raw", "cooked"}
SOURCE_ORDER = {"public_label": 0, "manufacturer_product_card": 1, "retailer_product_card": 2}
TEXT_FIELDS = ("product", "brand", "manufacturer", "region")
ROW_KEYS = set(TEXT_FIELDS) | {
    "id", "category", "state", "package_grams", "region_source_url", "search_terms", "reference_ids", "sources",
}
SOURCE_KEYS = {"url", "kind", "checked_on", "basis", "facts", "confirmed"}


class InvalidCatalog(ValueError):
    """Входные данные не соответствуют формату импорта."""


def require(condition, message):
    if not condition:
        raise InvalidCatalog(message)


def normalized(text):
    return " ".join(text.casefold().replace("ё", "е").split())


def is_text(value):
    return (isinstance(value, str) and 0 < len(value) <= 120 and value == value.strip()
            and value.isprintable())


def is_number(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum


def source_url(value):
    require(isinstance(value, str) and 0 < len(value) <= 1000
            and value.isprintable() and not any(c.isspace() or c == "\\" for c in value), "Некорректная ссылка")
    url = urlsplit(value)
    require(url.scheme == "https" and url.hostname == url.netloc and not url.query and not url.fragment
            and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:[a-z]{2,}|xn--[a-z0-9-]+)", url.netloc)
            and bool(url.path) and not url.netloc.endswith((".local", ".internal", ".localhost")),
            "Укажите каноническую публичную HTTPS-ссылку без параметров")


def validate_source(source):
    require(isinstance(source, dict) and SOURCE_KEYS <= source.keys() <= SOURCE_KEYS | {"page_sha256"},
            "Некорректные поля источника")
    source_url(source["url"])
    require(isinstance(source["kind"], str) and source["kind"] in SOURCE_ORDER, "Неизвестный тип источника")
    require(source["basis"] in ("per_100g", "per_100ml", "unknown"), "Неизвестная единица источника")
    require(type(source["confirmed"]) is bool, "Укажите, подтверждён ли источник")
    checked = source["checked_on"]
    require(isinstance(checked, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", checked), "Укажите дату сверки")
    date.fromisoformat(checked)
    facts = source["facts"]
    require(isinstance(facts, dict) and facts.keys() <= LIMITS.keys() and
            all(value is None or is_number(value, LIMITS[key]) for key, value in facts.items()),
            "Некорректные значения КБЖУ")
    if "page_sha256" in source:
        digest = source["page_sha256"]
        require(isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest), "Некорректный отпечаток страницы")


def validate_row(row, reference_ids):
    require(isinstance(row, dict) and ROW_KEYS <= row.keys() <= ROW_KEYS | {"fat_percent", "hold_reason"},
            "Некорректные поля товара")
    item_id = row["id"]
    require(isinstance(item_id, str) and re.fullmatch(r"ru:[a-z0-9]+(?:-[a-z0-9]+)*", item_id)
            and len(item_id) <= 40, "Некорректный ID товара")
    require(all(is_text(row[key]) for key in TEXT_FIELDS), "Укажите товар, марку, производителя и регион")
    source_url(row["region_source_url"])
    require(isinstance(row["category"], str) and re.fullmatch(r"[a-z]+(?:-[a-z]+)*", row["category"]),
            "Некорректная категория")
    require(isinstance(row["state"], str) and row["state"] in STATES, "Некорректное состояние товара")
    require(type(row["package_grams"]) is int and 0 < row["package_grams"] <= 10000,
            "Укажите массу нетто в граммах")
    require(isinstance(row["search_terms"], list) and all(map(is_text, row["search_terms"])),
            "Некорректные поисковые названия")
    require(isinstance(row["reference_ids"], list) and all(isinstance(item, str) and item in reference_ids
            for item in row["reference_ids"]), "Неизвестный справочный аналог")
    require("fat_percent" not in row or is_number(row["fat_percent"], 100), "Некорректная жирность")
    require("hold_reason" not in row or is_text(row["hold_reason"]), "Укажите причину отложенной сверки")
    require(isinstance(row["sources"], list) and row["sources"], "Укажите источники товара")
    for source in row["sources"]:
        validate_source(source)


def identity(row):
    return (*(normalized(row[field]) for field in TEXT_FIELDS), row["state"], row["package_grams"], row.get("fat_percent"))


def exact_names(row):
    return {normalized(name) for name in (row["name"], *row.get("aliases", []))}


def pick_source(row):
    # Расхождение в известном поле блокирует карточку даже при неполном втором источнике.
    eligible = [source for source in row["sources"] if source["confirmed"] and source["basis"] == "per_100g"]
    if any(len({s["facts"][key] for s in eligible if s["facts"].get(key) is not None}) > 1 for key in LIMITS):
        return None, "sources_disagree"
    if row.get("hold_reason"):
        return None, "review_pending"
    complete = [s for s in eligible if all(s["facts"].get(key) is not None for key in LIMITS)]
    if not complete:
        return None, "no_confirmed_complete_per_100g"
    return min(complete, key=lambda s: (SOURCE_ORDER[s["kind"]], -date.fromisoformat(s["checked_on"]).toordinal(),
                                        s["url"], s.get("page_sha256", ""))), None


def make_product(row, source):
    product, brand, grams = row["product"], row["brand"], row["package_grams"]
    name = f"{product} «{brand}», {grams} г"
    facts = dict(id=row["id"], name=name, source_url=source["url"], verified_at=source["checked_on"],
                 package_grams=grams, nutrient_basis="per_100g", **source["facts"])
    digest = sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    checked = date.fromisoformat(source["checked_on"]).strftime("%d.%m.%Y")
    source_name = {"manufacturer_product_card": "Карточка производителя", "retailer_product_card": "Карточка магазина",
                   "public_label": "Этикетка"}[source["kind"]]
    return {**facts, **{key: row[key] for key in (*TEXT_FIELDS, "region_source_url", "category", "state")},
            **({"fat_percent": row["fat_percent"]} if "fat_percent" in row else {}),
            **({"page_sha256": source["page_sha256"]} if "page_sha256" in source else {}),
            "aliases": [normalized(f"{product} {brand} {grams} г")],
            "search_terms": list(dict.fromkeys(map(normalized, [*row["search_terms"], brand, product,
                                                                 f"{product} {brand}"]))),
            "reference_ids": sorted(set(row["reference_ids"])), "source_kind": source["kind"],
            "source": f"{source_name} · {row['manufacturer']} · {row['region']} · {checked}",
            "facts_sha256": digest}


def same_label(first, second):
    keys = ("id", "name", "package_grams", "nutrient_basis", *LIMITS)
    return all(first.get(key) == second.get(key) for key in keys)


def build_catalog(manifest, legacy, reference_ids, previous):
    require(isinstance(manifest, dict) and manifest.keys() == {"schema_version", "entries"}
            and type(manifest["schema_version"]) is int and manifest["schema_version"] == 1
            and isinstance(manifest["entries"], list), "Неподдерживаемый манифест")
    entries = manifest["entries"]
    for row in entries:
        validate_row(row, reference_ids)

    ids, identities = Counter(row["id"] for row in entries), Counter(map(identity, entries))
    builtin = {row["id"]: row for row in legacy}
    existing = {row["id"]: row for row in previous}
    blocked, conflicts, unverified, matched = set(), {}, {}, set()
    products, owners = {}, defaultdict(set)
    for row in legacy:
        for alias in exact_names(row):
            owners[alias].add(row["id"])
    for row in entries:
        key = row["id"]
        if ids[key] > 1 or identities[identity(row)] > 1:
            conflicts[key] = "duplicate_identity"
            continue
        source, reason = pick_source(row)
        if source is None:
            (conflicts if reason == "sources_disagree" else unverified)[key] = reason
            continue
        product = make_product(row, source)
        if key in builtin:
            if same_label(product, builtin[key]):
                matched.add(key)
            else:
                conflicts[key] = "legacy_id_in_use"
            continue
        products[key] = product
        for alias in exact_names(product):
            owners[alias].add(key)

    for key, product in list(products.items()):
        if any(len(owners[alias]) > 1 for alias in exact_names(product)):
            conflicts[key] = "exact_name_in_use"
        elif key in existing and (not same_label(product, existing[key]) or identity(product) != identity(existing[key])):
            conflicts[key] = "accepted_values_changed"
        else:
            if key in existing:
                matched.add(key)
            continue
        del products[key]

    for key in existing.keys() - products.keys():
        blocked.add(key)
        if key not in conflicts and key not in unverified:
            conflicts[key] = "accepted_product_missing"

    snapshot = {"schema_version": 1, "products": [products[key] for key in sorted(products)]}
    report = {"added": sorted(products.keys() - matched), "matched": sorted(matched),
              "conflicts": conflicts, "unverified": unverified, "blocked": sorted(blocked)}
    return snapshot, report


def read_json(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Повторяющийся ключ в JSON")
        return obj
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def serialized(snapshot):
    return (json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def check_or_write(manifest_path, mode):
    require(not SNAPSHOT.is_symlink(), "Снимок не должен быть символической ссылкой")
    previous = read_json(SNAPSHOT)["products"] if SNAPSHOT.is_file() else []
    old_bytes = SNAPSHOT.read_bytes() if SNAPSHOT.is_file() else None
    legacy = [row for filename in LEGACY_FILES for row in read_json(DATA / filename)["products"]]
    references = {row["id"] for row in read_json(DATA / "nutrition.json")["products"]}
    snapshot, report = build_catalog(read_json(manifest_path), legacy, references, previous)
    payload = serialized(snapshot)
    report["snapshot_matches"] = old_bytes == payload
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if report["blocked"] or (mode == "check" and not report["snapshot_matches"]):
        return 1
    if mode == "write" and old_bytes != payload:
        with NamedTemporaryFile(dir=SNAPSHOT.parent, prefix=".regional-", delete=False) as out:
            temp = Path(out.name)
            try:
                out.write(payload)
                out.flush()
                temp.chmod(0o644)
                temp.replace(SNAPSHOT)
            finally:
                temp.unlink(missing_ok=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--write", dest="mode", action="store_const", const="write")
    modes.add_argument("--check", dest="mode", action="store_const", const="check")
    args = parser.parse_args()
    try:
        return check_or_write(args.manifest, args.mode)
    except InvalidCatalog as error:
        parser.exit(2, f"Импорт остановлен: {error}.\n")
    except (OSError, ValueError, KeyError, TypeError):
        parser.exit(2, "Импорт остановлен: не удалось прочитать или записать данные.\n")


if __name__ == "__main__":
    raise SystemExit(main())
