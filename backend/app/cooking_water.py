"""Буквальные случаи использования воды как среды приготовления."""

import re
import unicodedata


_WATER = re.compile(r"\bвод(?:а|ы|е|у|ой|ою)\b")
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


def only_cooking_water(title: str, instructions: list[str]) -> bool:
    """Разрешает только явное промывание, варку в воде и слив воды.

    Не выводит назначение воды из названия блюда. Неоднозначное употребление
    требует записи в ингредиентах, как и вода в тесте, соусе или напитке.
    Каждое упоминание проверяется отдельно, включая соседние предложения.
    """
    def normalized(value: str) -> str:
        return unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")

    if _WATER.search(normalized(title)):
        return False
    for instruction in instructions:
        clauses = [part for part in _CLAUSES.split(normalized(instruction)) if part.strip()]
        for index, clause in enumerate(clauses):
            mentions = list(_WATER.finditer(clause))
            if not mentions:
                continue
            if len(mentions) != 1 or _INCORPORATE.search(clause):
                return False
            immersed_for_boiling = (_IMMERSE.search(clause) and _INTO_WATER.search(clause)
                                    and index + 1 < len(clauses) and _BOIL.search(clauses[index + 1]))
            if not (_RINSE.search(clause) or _DRAIN.search(clause) or immersed_for_boiling
                    or (_BOIL.search(clause) and _IN_WATER.search(clause))):
                return False
    return True
