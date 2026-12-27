"""Подсказки по проверенным региональным карточкам для явного выбора."""

from decimal import Decimal
import re


NUMBER = r"[0-9]{1,5}(?:[.,][0-9]{1,3})?"
BOUNDARY = r"(?<![a-zа-я0-9-])(?<![0-9][.,])"
END = r"(?![a-zа-я0-9])"
WEIGHT = re.compile(rf"{BOUNDARY}({NUMBER})\s*(кг|kg|граммов|грамма|грамм|гр|г|g){END}")
FAT = re.compile(rf"{BOUNDARY}({NUMBER})\s*%{END}")
WORD = re.compile(r"[a-zа-я]+(?:-[a-zа-я]+)*")
ALLOWED_QUERY = re.compile(r"[a-zа-я0-9\s,.%()\"'«»—–-]+")
STATE_WORDS = {
    "dry": {"сухая", "сухой", "сухое", "сухие"},
    "chilled": {"охлажденная", "охлажденный", "охлажденное", "охлажденные"},
}


def _normalized(text: str) -> str:
    return text.casefold().replace("ё", "е").replace("‑", "-").replace("‐", "-")


def _decimal(value: str) -> Decimal:
    return Decimal(value.replace(",", "."))


def _criteria(query: str) -> tuple[set[str], Decimal | None, Decimal | None] | None:
    text = _normalized(query)
    if not 0 < len(text) <= 100 or not ALLOWED_QUERY.fullmatch(text) or re.search(r"-\s*[0-9]", text):
        return None
    masses, fats = list(WEIGHT.finditer(text)), list(FAT.finditer(text))
    if len(masses) > 1 or len(fats) > 1:
        return None
    rest = FAT.sub(" ", WEIGHT.sub(" ", text))
    words = set(WORD.findall(rest))
    if re.search(r"[0-9%]", rest) or not words or (len(words) < 2 and not (masses or fats)):
        return None
    grams = None
    if masses:
        amount, unit = masses[0].groups()
        grams = _decimal(amount) * (1000 if unit in {"кг", "kg"} else 1)
        if not 0 < grams <= 10000:
            return None
    fat = _decimal(fats[0][1]) if fats else None
    if fat is not None and not 0 <= fat <= 100:
        return None
    return words, grams, fat


def regional_candidates(query: str, cards: list[dict]) -> list[dict]:
    criteria = _criteria(query)
    if criteria is None:
        return []
    words, grams, fat = criteria
    result = []
    for card in cards:
        if grams is not None and card["package_grams"] != grams:
            continue
        if fat is not None and ("fat_percent" not in card or Decimal(str(card["fat_percent"])) != fat):
            continue
        # Учитываем признаки только одной карточки. Готовность и состав не угадываем.
        labels = (card["product"], card["brand"], card["manufacturer"], card["region"], *card["search_terms"])
        terms = {term for label in labels for term in WORD.findall(_normalized(label))}
        terms.update(STATE_WORDS.get(card["state"], ()))
        if words <= terms:
            result.append(card)
    return result
