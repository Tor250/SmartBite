"""Проверка названий ингредиентов по ограниченному словарю.

Словарь не является полной базой аллергенов или медицинским источником.
Новые варианты названий добавляются после проверки.
"""
from dataclasses import dataclass
import re
import unicodedata

from .exclusion_suggestions import exclusion_spelling_suggestions

# Здесь объединены только явно заданные варианты написания. Проверка не выявляет
# скрытые ингредиенты, производные продуктов, перекрёстное загрязнение и медицинскую совместимость.
ALIASES: dict[str, set[str]] = {
    "молоко": {"молоко", "молока", "молоком", "молоке", "коровье молоко", "молочный продукт"},
    "яйцо": {"яйцо", "яйца", "яйцом", "яйцами", "куриное яйцо", "яичный продукт"},
    "пшеница": {"пшеница", "пшеницы", "пшеницу", "пшеничная мука", "пшеничной муки", "мука пшеничная"},
    "арахис": {"арахис", "арахиса", "арахисом", "арахисе", "земляной орех"},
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
    "мука": {"мука", "муки", "мукой"},
    "овсяная крупа": {"овес", "овёс", "овсяная крупа", "овсяной крупы"},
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

EXCLUSION_GROUPS = {
    "алкоголь": {"алкоголь", "вино", "пиво", "спирт", "водка", "ром", "коньяк", "виски", "ликер"},
    "молоко": {"молоко", "йогурт", "греческий йогурт", "кефир", "сыр", "творог", "сметана", "сливочное масло"},
    "йогурт": {"йогурт", "греческий йогурт"},
    "рыба": {"рыба", "лосось", "минтай", "треска"},
    "кукуруза": {"кукуруза", "консервированная кукуруза"},
    "зелёный горошек": {"зелёный горошек", "консервированный горошек"},
}

def normalize_ingredient_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().strip()
    value = re.sub(r"\([^)]*\)", " ", value)
    value = re.sub(r"[^\w\s-]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


_ALIAS_TO_CANONICAL = {
    normalize_ingredient_name(alias): canonical
    for canonical, aliases in ALIASES.items()
    for alias in aliases
}
_AMBIGUOUS_MARKERS = (" или ", "по выбору", "смешанный состав", "неизвестный состав")


def canonical_name(value: str) -> str | None:
    normalized = normalize_ingredient_name(value)
    return _ALIAS_TO_CANONICAL.get(normalized)


def mentioned_known_ingredients(text: str) -> set[str]:
    """Находит явные упоминания известных ингредиентов в свободном тексте.

    Помогает обнаружить пропуски в структурированном списке ингредиентов.
    Не определяет неизвестные словоформы, скрытые компоненты и названия вне словаря.
    """
    normalized_text = normalize_ingredient_name(text)
    matches = []
    for canonical, variants in ALIASES.items():
        for variant in variants:
            normalized_variant = normalize_ingredient_name(variant)
            if not normalized_variant:
                continue
            phrase = r"\s+".join(re.escape(word) for word in normalized_variant.split())
            for match in re.finditer(rf"(?<!\w){phrase}(?!\w)", normalized_text):
                matches.append((match.start(), match.end(), canonical))
    # "Ржаной хлеб" не должен повторно считаться отдельным пшеничным хлебом.
    spans = []
    found = set()
    for start, end, canonical in sorted(matches, key=lambda match: match[1] - match[0], reverse=True):
        if not any(start < other_end and end > other_start for other_start, other_end in spans):
            found.add(canonical)
            spans.append((start, end))
    return found


def _normalize_exclusion_text(value: str) -> str:
    """Сохраняет слова внутри скобок и кавычек для проверки явных исключений."""
    value = unicodedata.normalize("NFKC", value).casefold().strip()
    value = re.sub(r"[^\w\s-]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def contains_excluded_name(text: str, exclusions: list[str]) -> bool:
    """Находит явно названное исключение во всём тексте, включая пояснения."""
    normalized_text = _normalize_exclusion_text(text)
    for exclusion in exclusions:
        canonical = canonical_name(exclusion)
        variants = set().union(*(ALIASES[name] for name in EXCLUSION_GROUPS.get(canonical, {canonical}))) if canonical else {exclusion}
        for variant in variants:
            normalized_variant = normalize_ingredient_name(variant)
            if not normalized_variant:
                continue
            phrase = r"\s+".join(re.escape(word) for word in normalized_variant.split())
            if re.search(rf"(?<!\w){phrase}(?!\w)", normalized_text):
                return True
    return False


@dataclass(frozen=True)
class CheckResult:
    allowed: bool
    reason: str | None = None


def check_exclusions(exclusions: list[str]) -> CheckResult:
    """Называет неподдерживаемые исключения и поле, где их можно исправить."""
    unknown = list(dict.fromkeys(item for item in exclusions if item.strip() and canonical_name(item) is None))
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
    return CheckResult(False, message + " Уточните поле «Исключить продукты» в форме или исключения в профиле.")


def check_ingredients(ingredients: list[str], exclusions: list[str]) -> CheckResult:
    """Разрешает показ, если все значимые названия удалось проверить.

    Неизвестные исключения отклоняются. При активных исключениях неизвестный
    ингредиент рецепта также блокирует показ. Медицинская совместимость не определяется.
    """
    if not ingredients:
        return CheckResult(False, "В рецепте нет списка ингредиентов.")

    supported = check_exclusions(exclusions)
    if not supported.allowed:
        return supported

    normalized_exclusions = {normalize_ingredient_name(item) for item in exclusions if normalize_ingredient_name(item)}
    canonical_exclusions = {
        canonical_name(item) for item in exclusions if canonical_name(item)
    }

    canonical_exclusions = set().union(*(EXCLUSION_GROUPS.get(name, {name}) for name in canonical_exclusions)) if canonical_exclusions else set()

    for item in ingredients:
        normalized = normalize_ingredient_name(item)
        if not normalized:
            return CheckResult(False, "Название одного из ингредиентов не указано.")
        if any(marker in f" {normalized} " for marker in _AMBIGUOUS_MARKERS) or "/" in item:
            return CheckResult(False, f"Не удалось однозначно проверить ингредиент: {item}.")

        if contains_excluded_name(item, exclusions):
            return CheckResult(False, f"В рецепте найдено пищевое исключение: {item}.")

        canonical = canonical_name(item)
        if normalized in normalized_exclusions or (canonical and canonical in canonical_exclusions):
            return CheckResult(False, f"В рецепте найдено пищевое исключение: {item}.")
        if exclusions and canonical is None:
            return CheckResult(False, f"Ингредиент не распознан словарём проверки: {item}.")

    return CheckResult(True)
