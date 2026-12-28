"""Проверка названий ингредиентов по ограниченному словарю.

Словарь не является полной базой аллергенов или медицинским источником.
Новые варианты названий добавляются после проверки.
"""
from dataclasses import dataclass
import re
import unicodedata

from .exclusion_suggestions import exclusion_spelling_suggestions
from .food_terms import ADJECTIVES, FOODS, NUTS
from .food_catalog import COLLECTION_NAMES, SHORT_NAMES, extend_catalog

# Здесь объединены только явно заданные варианты написания. Проверка не выявляет
# скрытые ингредиенты, производные продуктов, перекрёстное загрязнение и медицинскую совместимость.
ALIASES: dict[str, set[str]] = {
    "молоко": {"молоко", "молока", "молоком", "молоке", "молоку", "коровье молоко", "молочный продукт"},
    "яйцо": {"яйцо", "яйца", "яйцом", "яйцами", "яйцу", "яйцам", "яйцах", "яйце", "куриное яйцо", "яичный продукт"},
    "пшеница": {"пшеница", "пшеницы", "пшеницу", "пшеницей"},
    "арахис": {"арахис", "арахиса", "арахисом", "арахисе", "арахису", "земляной орех", "земляные орехи", "земляного ореха", "земляных орехов"},
    "соя": {"соя", "сои", "сою", "соей", "соевые бобы", "соевых бобов"},
    "кунжут": {"кунжут", "кунжута", "кунжутом", "семена кунжута", "семенами кунжута"},
    "рыба": {"рыба", "рыбы", "рыбу", "рыбой", "рыбное филе", "рыбного филе"},
    "креветка": {"креветка", "креветки", "креветок", "креветкой", "креветками"},
    "рис": {"рис", "риса", "рисом", "рисе", "рисовая крупа", "рисовой крупы"},
    "томат": {
        "томат", "томата", "томаты", "томатами", "помидор", "помидора", "помидоры", "помидорами"
    },
    "лук": {"лук", "лука", "луком", "репчатый лук", "репчатым луком"},
    "картофель": {"картофель", "картофеля", "картофелем", "картошка", "картошки", "картошку", "картошкой"},
    "курица": {
        "курица", "курицы", "курицу", "курицей", "куриное мясо", "куриного мяса", "куриное филе", "мясо курица"
    },
    "гречка": {"гречка", "гречки", "гречку", "гречкой", "гречневая крупа", "гречневой крупы"},
    "соль": {"соль", "соли", "солью"},
    "вода": {"вода", "воды", "воде", "воду", "водой", "водою", "кипяток", "кипятка", "кипятку", "кипятком", "кипятке"},
}
# Группы относятся к названиям продуктов; это не правила совместимости лекарств.
ALIASES.update({
    "морковь": {"морковь", "моркови", "морковью"},
    "огурец": {"огурец", "огурцы", "огурца", "огурцом", "огурцов"},
    "хлеб": {"хлеб", "хлеба", "хлебом", "пшеничный хлеб", "пшеничного хлеба"},
    "ржаной хлеб": {"ржаной хлеб", "ржаного хлеба"},
    "йогурт": {"йогурт", "йогурта", "йогуртом", "натуральный йогурт"},
    "греческий йогурт": {
        "греческий йогурт", "греческого йогурта", "греческим йогуртом", "греческом йогурте",
        "йогурт греческий", "йогурта греческого", "йогуртом греческим",
    },
    "кефир": {"кефир", "кефира", "кефиром"},
    "сыр": {"сыр", "сыра", "сыром", "твердый сыр", "тёртый сыр", "тертый сыр"},
    "творог": {"творог", "творога", "творогом"},
    "сметана": {"сметана", "сметаны", "сметаной"},
    "сливочное масло": {"сливочное масло", "сливочного масла", "сливочным маслом"},
    "подсолнечное масло": {"подсолнечное масло", "подсолнечного масла", "подсолнечным маслом"},
    "оливковое масло": {"оливковое масло", "оливкового масла", "оливковым маслом"},
    "сахар": {"сахар", "сахара", "сахаром", "сахарный песок"},
    "мука": {"мука", "муки", "мукой", "муку", "муке"},
    "овсяная крупа": {"овсяная крупа", "овсяной крупы", "овсяную крупу", "овсяной крупой", "овсяной крупе"},
    "чечевица": {"чечевица", "чечевицы", "чечевицей"},
    "макароны": {"макароны", "макарон", "макаронами"},
    "банан": {"банан", "банана", "бананы", "бананов"},
    "яблоко": {"яблоко", "яблоки", "яблока", "яблок", "яблоками"},
    "лосось": {"лосось", "лосося", "лососем", "семга", "сёмга", "семги", "сёмги"},
    "минтай": {"минтай", "минтая", "минтаем", "минтае", "филе минтая"},
    "треска": {"треска", "трески", "треску", "треской", "треске", "филе трески"},
    "кукуруза": {"кукуруза", "кукурузы", "кукурузу", "кукурузой", "кукурузе"},
    "консервированная кукуруза": {
        "консервированная кукуруза", "консервированной кукурузы", "консервированную кукурузу",
        "консервированной кукурузой", "консервированной кукурузе", "кукуруза консервированная",
        "кукурузы консервированной", "кукурузу консервированную", "кукурузой консервированной",
    },
    "зелёный горошек": {
        "горошек", "горошка", "горошком", "горошке",
        "зелёный горошек", "зелёного горошка", "зелёным горошком", "зелёном горошке",
        "зеленый горошек", "зеленого горошка", "зеленым горошком", "зеленом горошке",
    },
    "консервированный горошек": {
        "консервированный горошек", "консервированного горошка", "консервированным горошком",
        "консервированном горошке", "горошек консервированный", "горошка консервированного",
        "горошком консервированным", "консервированный зелёный горошек",
        "консервированного зелёного горошка", "консервированным зелёным горошком",
        "консервированный зеленый горошек", "консервированного зеленого горошка",
        "консервированным зеленым горошком", "зелёный горошек консервированный",
        "зеленый горошек консервированный",
    },
    "говяжий фарш": {"говяжий фарш", "говяжьего фарша", "говяжьим фаршем"},
    "зверобой": {"зверобой", "зверобоя", "зверобоем", "трава зверобоя"},
    "алкоголь": {"алкоголь", "алкоголя", "алкоголем", "спиртные напитки"},
    "вино": {"вино", "вина", "вином", "красное вино", "белое вино", "сухое вино", "красного вина", "белого вина"},
    "пиво": {"пиво", "пива", "пивом"},
    "спирт": {"спирт", "спирта", "спиртом", "этанол", "этанола"},
    "водка": {"водка", "водки", "водкой"},
    "ром": {"ром", "рома", "ромом"},
    "коньяк": {"коньяк", "коньяка", "коньяком"},
    "виски": {"виски"},
    "ликер": {"ликер", "ликёр", "ликера", "ликёра"},
})
# Проверенные словоформы прежних продуктов; категории и состояния не объединяются.
for canonical, variants in {
    "курица": {"куриная грудка", "филе куриной грудки", "грудка куриная", "куриной грудки",
               "куриную грудку", "куриной грудкой", "куриного филе", "куриным филе"},
    "рис": {"белый рис", "белого риса", "белым рисом"},
    "морковь": {"морковка", "морковки", "морковку", "морковкой"},
    "оливковое масло": {"масло оливковое", "масла оливкового", "маслом оливковым"},
    "яйцо": {"яиц"},
    "ржаной хлеб": {"хлеб ржаной", "хлеба ржаного", "хлебом ржаным"},
}.items():
    ALIASES[canonical].update(variants)

ALIASES.update({name: forms | {name} for name, forms in FOODS.items()})

EXCLUSION_GROUPS = {
    "овёс": {"овёс", "овсяная крупа", "овсяная мука", "овсяные хлопья"},
    "мука": {"мука", "овсяная мука", "миндальная мука"},
    "миндаль": {"миндаль", "миндальная мука"},
    "орехи": {"орехи", "миндальная мука", *NUTS},
    "зелень": {"зелень", "кинза", "петрушка", "укроп", "базилик"},
    "алкоголь": {"алкоголь", "вино", "пиво", "спирт", "водка", "ром", "коньяк", "виски", "ликер"},
    "молоко": {"молоко", "йогурт", "греческий йогурт", "кефир", "сыр", "творог", "сметана", "сливочное масло"},
    "йогурт": {"йогурт", "греческий йогурт"},
    "рыба": {"рыба", "лосось", "минтай", "треска"},
    "кукуруза": {"кукуруза", "консервированная кукуруза"},
    "зелёный горошек": {"зелёный горошек", "консервированный горошек"},
}

extend_catalog(ALIASES, EXCLUSION_GROUPS)


def _fold(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").replace("\u0301", "").strip()


def normalize_ingredient_name(value: str) -> str:
    value = _fold(value)
    value = re.sub(r"\([^)]*\)", " ", value)
    value = re.sub(r"[^\w\s-]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _alias_index() -> dict[str, str]:
    index = {}
    for name, forms in ALIASES.items():
        for form in forms:
            key = normalize_ingredient_name(form)
            if not key or index.setdefault(key, name) != name:
                raise ValueError("Одно написание не может означать два разных продукта.")
    return index


_ALIAS_TO_CANONICAL = _alias_index()
_AMBIGUOUS_MARKERS = (" или ", "по выбору", "смешанный состав", "неизвестный состав")


def canonical_name(value: str) -> str | None:
    return _ALIAS_TO_CANONICAL.get(normalize_ingredient_name(value))


def _words(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\w+", _fold(text)))


# Для шагов выбираем самое длинное название. Для запретов учитываем и
# вложенные упоминания, включая слова в скобках и части через дефис.
_PHRASES = {_words(alias): name for alias, name in _ALIAS_TO_CANONICAL.items()}
_MAX_WORDS = max(map(len, _PHRASES))
_ADJECTIVE_NAMES = {
    stem + ending: name
    for name, stems in ADJECTIVES.items() for stem in stems
    for ending in ("ый", "ой", "ая", "ое", "ые", "ого", "ую", "ым", "ому", "ых", "ыми", "ом",
                   "ий", "ья", "ье", "ьи", "ьей", "ьего", "ьим", "ью", "ьих", "ьими")
}


def _mentions(words: tuple[str, ...]):
    for start in range(len(words)):
        for end in range(min(start + _MAX_WORDS, len(words)), start, -1):
            name = _PHRASES.get(words[start:end])
            if name:
                yield start, end, name


def mentioned_known_ingredients(text: str) -> set[str]:
    """«Ржаной хлеб» и «овсяная мука» в шаге означают по одному продукту."""
    return _distinct_names(_words(normalize_ingredient_name(text)))


def _distinct_names(words: tuple[str, ...]) -> set[str]:
    matches = _mentions(words)
    used = set()
    found = set()
    for start, end, name in sorted(matches, key=lambda match: match[0] - match[1]):
        span = range(start, end)
        if used.isdisjoint(span):
            found.add(name)
            used.update(span)
    return found


@dataclass(frozen=True)
class ExclusionRules:
    """Разбор не меняет исходный профиль и не содержит вывода модели."""
    names: tuple[str, ...]
    blocked: frozenset[str]
    unknown: tuple[str, ...]


_EXCLUSION_PREFIX = re.compile(
    r"^(?:без |не добавля(?:ть|й) |исключи(?:ть)? |(?:у меня )?аллергия(?: на |: *))"
)


def resolve_exclusions(exclusions: list[str]) -> ExclusionRules:
    """Только явный список. Союз «или», уточнения и отрицания требуют правки."""
    names: dict[str, None] = {}
    unknown: dict[str, None] = {}
    for original in exclusions:
        if not original.strip():
            continue
        parts = re.split(r"[,;\r\n]+|(?i:\s+и\s+)", original.strip())
        for part in parts:
            raw = part.strip()
            key = " ".join(_fold(raw).split())
            key = _EXCLUSION_PREFIX.sub("", key.removesuffix("."))
            # У исключения нельзя отбросить скобки и тем самым потерять запрет.
            name = _ALIAS_TO_CANONICAL.get(key)
            if name:
                names[name] = None
            else:
                unknown[raw or original.strip()] = None
    blocked = frozenset(member for name in names for member in EXCLUSION_GROUPS.get(name, {name}))
    return ExclusionRules(tuple(names), blocked, tuple(unknown))


def _matches(text: str, blocked: frozenset[str]) -> bool:
    if not blocked:
        return False
    words = _words(text)
    return (any(name in blocked for _, _, name in _mentions(words))
            or any(_ADJECTIVE_NAMES.get(word) in blocked for word in words))


def contains_excluded_name(text: str, exclusions: list[str]) -> bool:
    """Проверка всего текста, в том числе пояснений к названию."""
    rules = resolve_exclusions(exclusions)
    if _matches(text, rules.blocked):
        return True
    words = _words(text)
    for value in rules.unknown:
        phrase = _words(value)
        if phrase and any(words[i:i + len(phrase)] == phrase for i in range(len(words))):
            return True
    return False


@dataclass(frozen=True)
class CheckResult:
    allowed: bool
    reason: str | None = None
    reason_code: str | None = None


def check_exclusions(exclusions: list[str]) -> CheckResult:
    """Называет неподдерживаемые исключения и поле, где их можно исправить."""
    unknown = resolve_exclusions(exclusions).unknown
    if not unknown:
        return CheckResult(True)
    visible = ", ".join("«" + re.sub(r"\s+", " ", value).strip()[:100] + "»" for value in unknown[:3])
    message = ("Исключение " + visible + " пока не поддерживается словарём проверки."
               if len(unknown) == 1 else "Исключения " + visible + " пока не поддерживаются словарём проверки.")
    hints = []
    for value in unknown[:3]:
        suggestions = exclusion_spelling_suggestions(value, _ALIAS_TO_CANONICAL)
        if suggestions:
            shown = re.sub(r"\s+", " ", value).strip()[:100]
            hints.append("для «" + shown + "» — " + ", ".join("«" + name + "»" for name in suggestions))
    if hints:
        message += (" Похожие по написанию названия: " + "; ".join(hints)
                    + ". Проверьте смысл и исправьте запись вручную.")
    message += " Перечислите продукты через запятую, например «миндаль, кешью»."
    return CheckResult(False, message + " Уточните поле «Что не добавлять в этот рецепт» или пищевые исключения в профиле.",
                       "unsupported_exclusion")


# Общее название в составе недостаточно точно, если исключён один из видов.
# Не распространяем этот запрет на другой явно названный вид.
_UNSPECIFIED = {
    **SHORT_NAMES,
    "орехи": EXCLUSION_GROUPS["орехи"],
    "рыба": EXCLUSION_GROUPS["рыба"],
    "овёс": EXCLUSION_GROUPS["овёс"],
    "зелень": EXCLUSION_GROUPS["зелень"],
    "мука": EXCLUSION_GROUPS["мука"] | {"овёс", "миндаль"},
}
_GENERIC = COLLECTION_NAMES | {"орехи", "рыба", "овёс", "зелень", "мука"}


def _specific_enough(name: str, rules: ExclusionRules) -> bool:
    return name not in _GENERIC and not rules.blocked.intersection(_UNSPECIFIED.get(name, ()))


# Уточнения внешнего вида допустимы только для проверки состава. Удалять их
# при сравнении запасов нельзя. «Сухой» может обозначать отдельный продукт
# (например, сухое молоко), поэтому вне скобок проверяем его в составе всей фразы.
_APPEARANCE = re.compile(
    r"(?:свеж|цел|крупн|мелк|рублен|нарезанн|измельченн|очищенн|молот|спел|зрел|"
    r"замороженн|свежеморожен|свежезамороженн|охлажденн|промыт|терт|натерт)"
    r"(?:ый|ий|ой|ая|ее|ое|ие|ые|ого|ую|ых|их|ыми|ими|им|ым|ом|ей)"
)
_PLAIN_ANNOTATION = re.compile(r"\((?:сух(?:ой|ая|ое|ие)|сыр(?:ой|ая|ое|ые)|свеж(?:ий|ая|ее|ие))\)")


def _composition_name(item: str) -> str | None:
    """Распознаёт описание одного продукта, даже если всей фразы нет в словаре."""
    full = _PLAIN_ANNOTATION.sub(" ", _fold(item))
    if re.search(r"[^а-яa-z\s-]", full):
        return None
    words = full.split()
    direct = _ALIAS_TO_CANONICAL.get(" ".join(words))
    if direct:
        return direct
    if len(words) >= 3 and words[0] in {"мелко", "крупно"} and _APPEARANCE.fullmatch(words[1]):
        words.pop(0)
    while words and _APPEARANCE.fullmatch(words[0]):
        words.pop(0)
    while words and _APPEARANCE.fullmatch(words[-1]):
        words.pop()
    return _ALIAS_TO_CANONICAL.get(" ".join(words))


def suggested_ingredients(rules: ExclusionRules) -> list[str]:
    """Доступные генератору примеры простых продуктов, без общих категорий."""
    return sorted(name for name in ALIASES if _specific_enough(name, rules) and not _matches(name, rules.blocked)
                  and name not in EXCLUSION_GROUPS.get("алкоголь", ()) and name != "зверобой")


def preferred_stock(products: list[str], raw: str | None, rules: ExclusionRules) -> list[str]:
    """Подсказка модели для смешанного списка. Не заменяет разбор source_products."""
    items = re.split(r"[,;\r\n]+", raw) if raw else products
    items = [item.strip() for item in items if item.strip()]
    if not 2 <= len(items) <= 40:
        return []
    choices = []
    for item in items:
        if len(item) > 100:
            continue
        name = _composition_name(item)
        if (name and _specific_enough(name, rules) and name not in rules.blocked
                and not _matches(item, rules.blocked)):
            choices.append(item)
    return choices if len(choices) < len(items) else []


def _unresolved(item: str) -> CheckResult:
    shown = " ".join(item.split())[:100]
    return CheckResult(False, f"Не удалось проверить «{shown}» с вашими исключениями. "
                       "Уточните название продукта или перечислите его состав по отдельности.",
                       "unverified_ingredient")


def check_ingredients(ingredients: list[str], exclusions: list[str],
                      recipe_text: tuple[str, ...] = ()) -> CheckResult:
    """Обязательная проверка состава, названия и каждого шага без вызова модели."""
    if not ingredients:
        return CheckResult(False, "В рецепте нет списка ингредиентов.")
    rules = resolve_exclusions(exclusions)
    if rules.unknown:
        return check_exclusions(exclusions)

    # Явный конфликт важнее нераспознанного имени в начале списка.
    for item in ingredients:
        if _matches(item, rules.blocked):
            return CheckResult(False, f"В рецепте найдено пищевое исключение: {item}.", "excluded_ingredient")
    if any(_matches(text, rules.blocked) for text in recipe_text):
        return CheckResult(False, "В названии или шагах найдено упоминание пищевого исключения.",
                           "excluded_ingredient")

    identified = set()
    for item in ingredients:
        normalized = normalize_ingredient_name(item)
        if not normalized:
            return CheckResult(False, "Название одного из ингредиентов не указано.")
        full = _fold(item)
        if any(marker in f" {normalized} " for marker in _AMBIGUOUS_MARKERS) or "/" in full:
            return CheckResult(False, f"Не удалось однозначно проверить ингредиент: {item}.",
                               "unverified_ingredient")
        if not rules.blocked:
            continue
        if canonical_name(item) in rules.blocked:
            return CheckResult(False, f"В рецепте найдено пищевое исключение: {item}.", "excluded_ingredient")
        name = _composition_name(item)
        if name is None or name in COLLECTION_NAMES:
            return _unresolved(item)
        if name in rules.blocked:
            return CheckResult(False, f"В рецепте найдено пищевое исключение: {item}.", "excluded_ingredient")
        if rules.blocked.intersection(_UNSPECIFIED.get(name, ())):
            return _unresolved(item)
        identified.add(name)

    # В старой карточке общий термин мог остаться только в тексте шага.
    # Разрешаем короткую ссылку «орехи» на перечисленные виды, но не догадку.
    ambiguous = {category for category, kinds in _UNSPECIFIED.items()
                 if rules.blocked & kinds and not identified.intersection(kinds)}
    if ambiguous:
        for text in recipe_text:
            words = _words(text)
            mentions = _distinct_names(words)
            # В «рисовой муке» прилагательное уже часть конкретного названия.
            # Запрет самого риса выше проверялся по всему тексту, в том числе
            # по вложенным словам. Здесь ищем только неуточнённые ссылки.
            covered = {i for start, end, _ in _mentions(words) for i in range(start, end)}
            mentions.update(_ADJECTIVE_NAMES[word] for i, word in enumerate(words)
                            if i not in covered and word in _ADJECTIVE_NAMES)
            if unresolved := ambiguous & mentions:
                return _unresolved(sorted(unresolved)[0])
    return CheckResult(True)
