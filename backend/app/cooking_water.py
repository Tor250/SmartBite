"""Буквальные случаи использования обычной воды при приготовлении."""

import re
import unicodedata


_WATER = re.compile(r"\b(?:вод(?:а|ы|е|у|ой|ою)|кипят(?:ок|ка|ку|ком|ке))\b")
_PLAIN_POUR = re.compile(
    r"(?:залейте|залить|заливаем)\s+(?:(?:рис|плов|крупу|смесь|все|содержимое)\s+)?"
    r"(?:(?:горячей|холодной|кипящей)\s+)?(?:водой|водою|кипятком)"
)
_CLAUSES = re.compile(r"[.!?;,\n]+|\b(?:и|затем|далее|после чего)\b")
_RINSE = re.compile(
    r"\b(?:промойте|промой|промыть|промывайте|промываем|промывают|"
    r"вымойте|вымыть|мойте|мыть|ополосните|ополоснуть|сполосните)\b"
)
_BOIL = re.compile(
    r"\b(?:отварите|отварить|отваривайте|отвариваем|отваривают|"
    r"сварите|сварить|варите|варить|варим|варят|"
    r"бланшируйте|бланшировать)\b"
)
_IN_WATER = re.compile(r"\b(?:в|во)\s+(?:[а-я]+\s+){0,3}воде\b")
_IMMERSE = re.compile(r"\b(?:положите|поместите|опустите|погрузите)\b")
_INTO_WATER = re.compile(r"\bв\s+(?:[а-я]+\s+){0,3}воду\b")
_DRAIN = re.compile(r"\b(?:слейте|слить|сливайте|сливаем|сливают)\b")
_INCORPORATE = re.compile(
    r"\b(?:добав[а-я]*|влей[а-я]*|влить|влива[а-я]*|смеш[а-я]*|"
    r"развед[а-я]*|развести|разбав[а-я]*|раствор[а-я]*|"
    r"замес[а-я]*|замеш[а-я]*|пей[а-я]*|выпей[а-я]*)\b"
)


def _normalized(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").strip()


def is_plain_water(name: str) -> bool:
    """Не относит к бесплатному ресурсу напитки, отвары и воду с добавками."""
    return _WATER.fullmatch(_normalized(name)) is not None


def unlisted_water_use(title: str, instructions: list[str]) -> str | None:
    """Возвращает среду приготовления, явную заливку или неопределённый случай.

    В названии и неоднозначных шагах по-прежнему требуется явный ингредиент.
    Только буквальная заливка обычной водой допускает восстановление состава.
    """
    if _WATER.search(_normalized(title)):
        return None
    incorporated = False
    for instruction in instructions:
        clauses = [part.strip() for part in _CLAUSES.split(_normalized(instruction)) if part.strip()]
        for index, clause in enumerate(clauses):
            mentions = list(_WATER.finditer(clause))
            if not mentions:
                continue
            if len(mentions) != 1 or _INCORPORATE.search(clause):
                return None
            if _PLAIN_POUR.fullmatch(clause):
                incorporated = True
                continue
            immersed_for_boiling = (_IMMERSE.search(clause) and _INTO_WATER.search(clause)
                                    and index + 1 < len(clauses) and _BOIL.search(clauses[index + 1]))
            if not (_RINSE.search(clause) or _DRAIN.search(clause) or immersed_for_boiling
                    or (_BOIL.search(clause) and _IN_WATER.search(clause))):
                return None
    return "ingredient" if incorporated else "medium"
