"""Публичное описание действующего словаря без изменения правил проверки."""
from dataclasses import dataclass

from .safety import ALIASES, EXCLUSION_GROUPS


@dataclass(frozen=True)
class ExclusionEntry:
    name: str
    aliases: tuple[str, ...]
    also_excludes: tuple[str, ...]


def exclusion_reference() -> tuple[ExclusionEntry, ...]:
    """Возвращает независимый снимок названий и явно расширяемых групп."""
    entries = []
    for name in sorted(ALIASES):
        variants = ALIASES[name]
        covered = EXCLUSION_GROUPS.get(name, {name})
        if name not in variants or name not in covered or not set(covered).issubset(ALIASES):
            raise ValueError("Не удалось построить согласованный справочник исключений.")
        entries.append(ExclusionEntry(name=name, aliases=(name, *sorted(variants - {name})),
                                       also_excludes=tuple(sorted(set(covered) - {name}))))
    if not entries:
        raise ValueError("Словарь исключений пуст.")
    return tuple(entries)
