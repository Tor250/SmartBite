"""Проверка буквального источника названий, выделенных моделью из свободного ввода."""
from bisect import bisect_left, bisect_right
from functools import lru_cache
import unicodedata


_MAX_SEARCH_STATES = 10_000


class ProductSourceError(ValueError):
    """Модель указала продукт без подтверждённого независимого фрагмента ввода."""


def _tokens(value: str) -> tuple[str, ...]:
    """Приводит регистр/ё и разделители, сохраняя Unicode-границы слов."""
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    # Метки ударения и невидимые форматные символы не создают новую границу
    # внутри слова: «рис‍овый» не должен превращаться в отдельное «рис».
    text = "".join(
        character if character.isalnum() or unicodedata.category(character).startswith("M")
        or unicodedata.category(character) == "Cf" else " "
        for character in value
    )
    return tuple(text.split())


def interpreted_products(raw: str, candidates: object) -> list[str]:
    """Подтверждает явные неперекрывающиеся названия и возвращает их по порядку ввода.

    Это буквальная проверка источника, не определение съедобности или состава.
    Не требует использования всех слов ввода и не вызывает внешние сервисы.
    Сложный перебор ограничен; при превышении бюджета результат отклоняется.
    """
    if not isinstance(raw, str) or len(raw) > 4000:
        raise ProductSourceError("Исходный список должен быть строкой не длиннее 4000 символов.")
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 40:
        raise ProductSourceError("Модель должна выделить от 1 до 40 названий продуктов.")

    source = _tokens(raw)
    names: list[str] = []
    normalized_names: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()
    for value in candidates:
        if not isinstance(value, str) or not 1 <= len(value) <= 100:
            raise ProductSourceError("Каждое название должно быть строкой длиной от 1 до 100 символов.")
        value = value.strip()
        tokens = _tokens(value)
        if not tokens or not any(character.isalnum() for character in "".join(tokens)):
            raise ProductSourceError("Модель вернула пустое название продукта.")
        if tokens not in seen:
            names.append(value)
            normalized_names.append(tokens)
            seen.add(tokens)

    starts: list[tuple[int, ...]] = []
    widths: list[int] = []
    for tokens in normalized_names:
        width = len(tokens)
        positions = tuple(
            start for start in range(len(source) - width + 1)
            if source[start:start + width] == tokens
        )
        if not positions:
            raise ProductSourceError("Модель указала продукт, которого нет в исходном списке.")
        starts.append(positions)
        widths.append(width)

    # Одно вхождение не подтверждает одновременно «куриная грудка» и «грудка».
    # Выбираем самое ограниченное название, затем исключаем пересечения у других.
    # Домены представлены битами вхождений; bisect убирает целый диапазон без
    # попарного перебора всех фрагментов длинного повторяющегося ввода.
    initial_domains = tuple((1 << len(positions)) - 1 for positions in starts)
    visited = 0

    @lru_cache(maxsize=_MAX_SEARCH_STATES)
    def assign(remaining: int, domains: tuple[int, ...]) -> tuple[tuple[int, int], ...] | None:
        nonlocal visited
        visited += 1
        if visited > _MAX_SEARCH_STATES:
            raise ProductSourceError("Не удалось подтвердить независимые названия: слишком много пересечений.")
        if not remaining:
            return ()
        indices = [index for index in range(len(names)) if remaining & (1 << index)]
        chosen = min(indices, key=lambda index: (domains[index].bit_count(), -widths[index], index))
        options = domains[chosen]
        while options:
            bit = options & -options
            options ^= bit
            occurrence = bit.bit_length() - 1
            start = starts[chosen][occurrence]
            end = start + widths[chosen]
            next_domains = list(domains)
            next_domains[chosen] = 0
            viable = True
            for other in indices:
                if other == chosen:
                    continue
                # Вхождение другого названия пересекается, когда его начало
                # строго правее start-width и строго левее end.
                lower = bisect_right(starts[other], start - widths[other])
                upper = bisect_left(starts[other], end)
                conflicts = ((1 << (upper - lower)) - 1) << lower
                next_domains[other] &= ~conflicts
                if not next_domains[other]:
                    viable = False
                    break
            if viable:
                tail = assign(remaining ^ (1 << chosen), tuple(next_domains))
                if tail is not None:
                    return ((chosen, start), *tail)
        return None

    matched = assign((1 << len(names)) - 1, initial_domains)
    if matched is None:
        raise ProductSourceError("Названия продуктов перекрываются в исходном списке.")
    return [names[index] for index, _start in sorted(matched, key=lambda item: item[1])]
