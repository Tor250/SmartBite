"""Описание введённых запретов через тот же разбор, что использует проверка рецепта."""

from dataclasses import dataclass
from typing import Literal

from .exclusion_reference import exclusion_reference
from .safety import resolve_exclusions


@dataclass(frozen=True)
class PreviewItem:
    name: str
    also_excludes: tuple[str, ...]


@dataclass(frozen=True)
class ExclusionPreview:
    status: Literal["empty", "resolved", "incomplete"]
    items: tuple[PreviewItem, ...]
    unknown: tuple[str, ...]
    total_excluded: int


def preview_exclusions(values: list[str]) -> ExclusionPreview:
    rules = resolve_exclusions(values)
    reference = {item.name: item for item in exclusion_reference()}
    items = tuple(PreviewItem(name, reference[name].also_excludes) for name in rules.names)
    covered = frozenset(member for item in items for member in (item.name, *item.also_excludes))
    if covered != rules.blocked or len(reference) > 512 or sum(len(item.also_excludes) for item in items) > 4096:
        raise ValueError("Не удалось построить согласованный разбор исключений.")
    status = "incomplete" if rules.unknown else "resolved" if items else "empty"
    return ExclusionPreview(status, items, rules.unknown, len(covered))
