"""Выбор только настроенных на сервере поставщиков; ключи остаются в адаптерах."""
from os import getenv
from .generator import StructuredRecipeGenerator


class ProviderUnavailable(ValueError):
    pass


def options():
    return [dict(id="default", name="По настройкам сервера", available=True),
        dict(id="gemini", name="Gemini", available=bool(getenv("GEMINI_API_KEY", "").strip())),
        dict(id="qwen", name="Qwen", available=bool(getenv("DASHSCOPE_API_KEY", "").strip()))]


def select_provider(name: str, default):
    if name == "default":
        return default
    if name == "gemini" and getenv("GEMINI_API_KEY", "").strip():
        from .gemini_adapter import create_client
    elif name == "qwen" and getenv("DASHSCOPE_API_KEY", "").strip():
        from .qwen_adapter import create_client
    else:
        raise ProviderUnavailable("Этот поставщик не настроен на сервере. Выберите доступный вариант.")
    return StructuredRecipeGenerator(create_client())
