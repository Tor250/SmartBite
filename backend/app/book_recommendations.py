"""Объяснимый подбор из уже проверенной личной книги без модели и хранилища.

Вызывающая сторона проверяет владельца, сохранение и текущие исключения.
Здесь только ранжирование: лайк +4, вкус 4–5 +3, буквальный вкус +2,
пересечение состава с другим понравившимся +1, недавнее название −2.
Повтор слова, ингредиента или источника не увеличивает соответствующий бонус.
Без сигналов порядок — дата создания и ID по убыванию. Наивные даты — UTC,
как в хранилище; осведомлённые даты приводятся к UTC.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from .safety import canonical_name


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

# Эти повседневные добавки не объясняют сходство вкусов сами по себе.
_SIMILARITY_IGNORED = frozenset({
    "соль", "вода", "подсолнечное масло", "оливковое масло", "сливочное масло",
})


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


def _recipe_signature(candidate: BookCandidate) -> tuple[str, tuple[str, ...]]:
    return (
        _normalized(candidate.title),
        tuple(sorted({_normalized(name) for name in candidate.ingredients})),
    )


def _meaningful_ingredients(candidate: BookCandidate) -> frozenset[str]:
    """Берём только известные точные формы; произвольные строки не сближаем."""
    return frozenset(
        canonical for ingredient in candidate.ingredients
        if (canonical := canonical_name(ingredient)) and canonical not in _SIMILARITY_IGNORED
    )


def _signals(
    candidate: BookCandidate,
    phrases: tuple[str, ...],
    recent: frozenset[str],
    learn_from_feedback: bool,
    similar_to_liked: bool = False,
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
    if learn_from_feedback and similar_to_liked:
        score += 1
        reasons.append("similar_to_liked")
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
    Другой прошедший проверку рецепт с лайком или вкусом 4–5 может дать
    небольшой бонус за известный общий ингредиент. Сам рецепт, точная копия,
    соль, вода, масла и неизвестные названия не служат таким объяснением.
    Дубликат — одинаковые нормализованные название и набор ингредиентов;
    из него остаётся лучший по сигналам, дате и ID вариант.
    """
    if limit <= 0:
        return []
    phrases = _positive_phrases(preferences) if use_preferences else ()
    recent = frozenset(
        name for title in recent_titles if (name := _normalized(title))
    ) if learn_from_feedback else frozenset()
    eligible = [
        candidate for candidate in candidates
        if not (learn_from_feedback and _feedback_rejected(candidate))
    ]
    positive_sources = []
    if learn_from_feedback:
        for source in eligible:
            if source.liked is True or (source.taste_score is not None and source.taste_score >= 4):
                ingredients = _meaningful_ingredients(source)
                if ingredients:
                    positive_sources.append((source.recipe_id, _recipe_signature(source), ingredients))
    ranked = []
    for candidate in eligible:
        signature = _recipe_signature(candidate)
        ingredients = _meaningful_ingredients(candidate) if positive_sources else frozenset()
        similar = any(
            source_id != candidate.recipe_id and source_signature != signature
            and bool(ingredients & source_ingredients)
            for source_id, source_signature, source_ingredients in positive_sources
        )
        score, reasons = _signals(candidate, phrases, recent, learn_from_feedback, similar)
        ranked.append((score, _utc_created_at(candidate), candidate.recipe_id, candidate, reasons))
    ranked.sort(key=lambda item: item[:3], reverse=True)
    selected = []
    seen_ids = set()
    seen_recipes = set()
    for _, _, _, candidate, reasons in ranked:
        signature = _recipe_signature(candidate)
        if candidate.recipe_id in seen_ids or signature in seen_recipes:
            continue
        seen_ids.add(candidate.recipe_id)
        seen_recipes.add(signature)
        selected.append(BookSuggestion(candidate.recipe_id, reasons))
        if len(selected) == limit:
            break
    return selected
