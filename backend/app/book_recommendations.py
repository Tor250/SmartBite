"""Объяснимый подбор из уже проверенной личной книги без модели и хранилища.

Вызывающая сторона проверяет владельца, сохранение и текущие исключения.
Здесь только ранжирование: лайк +4, вкус 4–5 +3, буквальный вкус +2,
недавнее название −2. Совпадения не складываются за повтор слова/предпочтения.
Без сигналов порядок — дата создания и ID по убыванию. Наивные даты — UTC,
как в хранилище; осведомлённые даты приводятся к UTC.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class BookCandidate:
    recipe_id: int
    title: str
    ingredients: tuple[str, ...]
    created_at: datetime
    liked: bool | None = None
    suitable: bool | None = None
    taste_score: int | None = None


@dataclass(frozen=True)
class BookSuggestion:
    recipe_id: int
    reasons: tuple[str, ...]


_NEGATIVE_WORDS = frozenset({
    "не", "без", "нет", "нельзя", "ненавижу", "избегаю", "избегать",
    "no", "not", "without", "hate", "avoid",
})
_NEGATIVE_PREFIXES = ("исключ", "нелюб", "неперенос", "нежел", "exclud")


def _words(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return tuple(re.findall(r"[^\W_]+", normalized))


def _normalized(text: str) -> str:
    return " ".join(_words(text))


def _positive_phrases(preferences: Sequence[str]) -> tuple[str, ...]:
    """Не превращаем отрицательную строку в положительный поисковый сигнал."""
    phrases = set()
    for preference in preferences:
        words = _words(preference)
        if words and not any(
            word in _NEGATIVE_WORDS or word.startswith(_NEGATIVE_PREFIXES)
            for word in words
        ):
            phrases.add(" ".join(words))
    return tuple(sorted(phrases))


def _matches_preference(candidate: BookCandidate, phrases: tuple[str, ...]) -> bool:
    """Сопоставляем целую фразу внутри одного названия, без морфологии и догадок."""
    fields = (candidate.title, *candidate.ingredients)
    return any(
        f" {phrase} " in f" {_normalized(field)} "
        for field in fields
        for phrase in phrases
    )


def _utc_created_at(candidate: BookCandidate) -> datetime:
    value = candidate.created_at
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _feedback_rejected(candidate: BookCandidate) -> bool:
    return (
        candidate.suitable is False
        or candidate.liked is False
        or (candidate.taste_score is not None and candidate.taste_score <= 2)
    )


def _signals(
    candidate: BookCandidate,
    phrases: tuple[str, ...],
    recent: frozenset[str],
    learn_from_feedback: bool,
) -> tuple[int, tuple[str, ...]]:
    score = 0
    reasons = []
    if learn_from_feedback:
        if candidate.liked is True:
            score += 4
            reasons.append("liked")
        if candidate.taste_score is not None and candidate.taste_score >= 4:
            score += 3
            reasons.append("high_taste")
    if phrases and _matches_preference(candidate, phrases):
        score += 2
        reasons.append("preference_match")
    if recent:
        if _normalized(candidate.title) in recent:
            score -= 2
        else:
            reasons.append("not_recent")
    return score, tuple(reasons) or ("saved",)


def rank_saved_recipes(
    candidates: Iterable[BookCandidate],
    *,
    preferences: Sequence[str],
    use_preferences: bool,
    learn_from_feedback: bool,
    recent_titles: Sequence[str],
    limit: int = 3,
) -> list[BookSuggestion]:
    """Возвращаем ID и закрытые причины, не выдавая баллы или исходные вкусы.

    Отключённые сигналы не читаются. Негативная обратная связь исключает
    рецепт только при включённом обучении. Пустая история не является
    доказательством разнообразия и не создаёт причину not_recent.
    Дубликат — одинаковые нормализованные название и набор ингредиентов;
    из него остаётся лучший по сигналам, дате и ID вариант.
    """
    if limit <= 0:
        return []
    phrases = _positive_phrases(preferences) if use_preferences else ()
    recent = frozenset(
        name for title in recent_titles if (name := _normalized(title))
    ) if learn_from_feedback else frozenset()
    ranked = []
    for candidate in candidates:
        if learn_from_feedback and _feedback_rejected(candidate):
            continue
        score, reasons = _signals(candidate, phrases, recent, learn_from_feedback)
        ranked.append((score, _utc_created_at(candidate), candidate.recipe_id, candidate, reasons))
    ranked.sort(key=lambda item: item[:3], reverse=True)
    selected = []
    seen_ids = set()
    seen_recipes = set()
    for _, _, _, candidate, reasons in ranked:
        signature = (
            _normalized(candidate.title),
            tuple(sorted({_normalized(name) for name in candidate.ingredients})),
        )
        if candidate.recipe_id in seen_ids or signature in seen_recipes:
            continue
        seen_ids.add(candidate.recipe_id)
        seen_recipes.add(signature)
        selected.append(BookSuggestion(candidate.recipe_id, reasons))
        if len(selected) == limit:
            break
    return selected
