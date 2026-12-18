"""Правила применения сохранённого профиля без зависимости от HTTP и СУБД."""
from dataclasses import dataclass


@dataclass(frozen=True)
class PersonalContext:
    preferences: list[str]
    exclusions: list[str]
    health_context: list[str]


def personal_context(profile, feedback: list[str], *, allow_health_context: bool = False) -> PersonalContext:
    if profile is None:
        return PersonalContext([], [], [])
    preferences = list(profile.preferences) if profile.use_preferences else []
    if profile.learn_from_feedback:
        preferences += feedback
    health = []
    if allow_health_context and profile.share_health_context:
        health = (["Заболевания (со слов пользователя): " + ", ".join(profile.conditions)] if profile.conditions else [])
        if profile.medications:
            health.append("Принимаемые препараты (со слов пользователя): " + ", ".join(profile.medications))
    return PersonalContext(preferences, list(dict.fromkeys(profile.exclusions + profile.allergies)), health)
