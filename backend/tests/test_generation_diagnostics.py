"""Проверки диагностики генерации без сохранения секретов и содержимого запросов."""
import json
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from app.gemini_adapter import GeminiRecipeJsonClient
from app.generator import RecipeGenerationError, StructuredRecipeGenerator
from app.observability import request_id_context


@pytest.mark.parametrize("error,kind,status", [
    (HTTPError("https://private.example/?key=private-key", 429, "private-error", {}, BytesIO(b"private-body")), "provider_http", 429),
    (HTTPError("https://private.example/", 503, "private-error", {}, None), "provider_http", 503),
    (TimeoutError("private-error"), "timeout", None),
    (URLError(TimeoutError("private-error")), "timeout", None),
    (URLError("private-error"), "network", None),
])
def test_provider_error_has_safe_category_and_request_id(error, kind, status, caplog):
    def fail(*args, **kwargs):
        raise error

    client = GeminiRecipeJsonClient("private-key", "model", opener=fail)
    token = request_id_context.set("diagnostic-test")
    try:
        with caplog.at_level("INFO", logger="smartbite.generator"):
            with pytest.raises(RecipeGenerationError):
                StructuredRecipeGenerator(client).generate("from_products", ["private-product"], [], "private-prompt")
    finally:
        request_id_context.reset(token)
    events = [json.loads(record.message) for record in caplog.records if record.name == "smartbite.generator" and json.loads(record.message).get("event") == "recipe_generator_call"]
    assert len(events) == 1
    assert events[0]["failure_kind"] == kind
    assert events[0].get("provider_http_status") == status
    assert events[0]["request_id"] == "diagnostic-test"
    assert "private-" not in json.dumps(events)
    assert "exc_info" not in events[0]


@pytest.mark.parametrize("response,kind", [
    ("private-invalid-json", "invalid_json"),
    (json.dumps({"status": "recipe", "title": "private-title"}), "invalid_response"),
])
def test_invalid_recipe_is_categorized_without_logging_generated_text(response, kind, caplog):
    class Client:
        def request_json(self, *args):
            return response

    with caplog.at_level("INFO", logger="smartbite.generator"):
        with pytest.raises(RecipeGenerationError):
            StructuredRecipeGenerator(Client()).generate("from_products", ["private-product"], [], None)
    events = [json.loads(record.message) for record in caplog.records if record.name == "smartbite.generator" and json.loads(record.message).get("event") == "recipe_generator_call"]
    assert events[-1]["failure_kind"] == kind
    assert "private-" not in json.dumps(events)
