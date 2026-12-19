"""REST-адаптер Google Gemini для общего интерфейса генерации рецептов."""
import json
import os
import random
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .recipe_schema import RECIPE_RESPONSE_SCHEMA
from .operation_metrics import provider_call, provider_attempt, provider_usage
from .provider_http import proxy_opener
from .observability import generator_logger, request_id_context


DEFAULT_MODEL = "gemini-3.5-flash-lite"
REQUEST_TIMEOUT_SECONDS = 25
MAX_PROVIDER_RESPONSE_BYTES = 100_000

class GeminiRecipeJsonClient:
    """Вызов Gemini Generate Content без передачи типов поставщика в прикладной код."""
    provider_name = "gemini"

    def __init__(self, api_key: str, model: str, opener=urlopen, response_schema=None):
        self._api_key = api_key
        self._model = model
        self._opener = opener
        self._response_schema = response_schema if response_schema is not None else RECIPE_RESPONSE_SCHEMA

    def for_schema(self, schema: dict):
        return GeminiRecipeJsonClient(self._api_key, self._model, self._opener, schema)

    def _read_response(self, request: Request) -> bytes:
        """Один повтор только при HTTP 503, в пределах общего времени запроса."""
        deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
        timeout = REQUEST_TIMEOUT_SECONDS
        for attempt in range(2):
            try:
                with provider_attempt():
                    with self._opener(request, timeout=timeout) as response:
                        return response.read(MAX_PROVIDER_RESPONSE_BYTES + 1)
            except HTTPError as error:
                error.close()
                if attempt != 0 or error.code != 503:
                    raise
                delay = random.uniform(1.0, 1.5)
                retry_after = error.headers.get("Retry-After", "") if error.headers else ""
                if retry_after:
                    # Не повторяем раньше указанного поставщиком срока. Дата требует ручного повтора.
                    if not retry_after.isascii() or not retry_after.isdigit():
                        raise
                    delay = max(delay, int(retry_after))
                if deadline - time.monotonic() <= delay:
                    raise
                generator_logger.info(json.dumps({
                    "event": "gemini_request_retry",
                    "request_id": request_id_context.get(),
                    "provider_http_status": 503,
                    "attempt": 2,
                    "delay_ms": round(delay * 1000),
                }, separators=(",", ":")))
                time.sleep(delay)
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    raise
        raise RuntimeError("Gemini request attempts exhausted")

    def request_json(self, system_instruction: str, input_json: str) -> str:
        provider_call()
        endpoint = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{quote(self._model, safe='-_.')}:generateContent"
        )
        request_body = {
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": input_json}]}],
            "generationConfig": {
                "responseFormat": {
                    "text": {
                        "mimeType": "APPLICATION_JSON",
                        "schema": self._response_schema,
                    }
                },
                "temperature": 0.3,
                "maxOutputTokens": 2048,
            },
        }
        request = Request(
            endpoint,
            data=json.dumps(request_body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": self._api_key},
            method="POST",
        )
        try:
            raw_response = self._read_response(request)
            if len(raw_response) > MAX_PROVIDER_RESPONSE_BYTES:
                raise ValueError("Gemini response is too large")
            payload = json.loads(raw_response)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as error:
            raise RuntimeError("Gemini API request failed") from error

        provider_usage(payload.get("usageMetadata") if isinstance(payload, dict) else None,
                       ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount", "totalTokenCount"))
        candidates = payload.get("candidates") if isinstance(payload, dict) else None
        if not isinstance(candidates, list) or not candidates:
            raise RuntimeError("Gemini returned no recipe candidate")
        parts = candidates[0].get("content", {}).get("parts", [])
        output = "".join(
            part.get("text", "") for part in parts if isinstance(part, dict)
        ) if isinstance(parts, list) else ""
        if not output.strip():
            raise RuntimeError("Gemini returned empty text")
        return output


def create_client() -> GeminiRecipeJsonClient:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Задайте GEMINI_API_KEY для подключения Gemini API.")

    model = os.getenv("SMARTBITE_GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    proxy = os.getenv("SMARTBITE_GEMINI_PROXY_URL", "").strip()
    return GeminiRecipeJsonClient(api_key, model, proxy_opener(proxy) if proxy else urlopen)
