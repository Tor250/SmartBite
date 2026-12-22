"""Подсказки написания из существующего словаря, без автоматического исправления."""
from collections.abc import Mapping
import re
import unicodedata


def _spelling(value):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    value = " ".join(value.split())
    # Не отбрасываем условия, числа, скобки и составные альтернативы ради совпадения.
    if not 3 <= len(value) <= 100 or not re.fullmatch(r"[а-яa-z]+(?:[ -][а-яa-z]+)*", value):
        return ""
    if set(value.split()) & {"не", "нет", "без", "кроме", "или", "и"} or value.startswith(("без", "не")):
        return ""
    return value


def _distance(left: str, right: str, maximum: int) -> int:
    """Ограниченное расстояние с соседней перестановкой; лишние клетки не считаются."""
    if abs(len(left) - len(right)) > maximum:
        return maximum + 1
    previous = list(range(len(right) + 1))
    before_previous = None
    for i, character in enumerate(left, 1):
        current = [maximum + 1] * (len(right) + 1)
        current[0] = i
        for j in range(max(1, i - maximum), min(len(right), i + maximum) + 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1,
                             previous[j - 1] + (character != right[j - 1]))
            if (before_previous is not None and j > 1 and character == right[j - 2]
                    and left[i - 2] == right[j - 1]):
                current[j] = min(current[j], before_previous[j - 2] + 1)
        before_previous, previous = previous, current
    return min(previous[-1], maximum + 1)


def exclusion_spelling_suggestions(value: str, known_aliases: Mapping[str, str]) -> tuple[str, ...]:
    """До трёх ближайших известных названий. Результат не разрешает исходный ввод."""
    query = _spelling(value)
    if not query:
        return ()
    maximum = 1 if len(query) < 7 else 2
    words = len(query.split())
    scores = {}
    for alias, canonical in known_aliases.items():
        candidate = _spelling(alias)
        if not candidate or len(candidate.split()) != words:
            continue
        score = _distance(query, candidate, maximum)
        if score == 0:
            return ()
        if score <= maximum:
            scores[canonical] = min(score, scores.get(canonical, maximum + 1))
    if not scores:
        return ()
    nearest = min(scores.values())
    return tuple(sorted(name for name, score in scores.items() if score == nearest)[:3])
