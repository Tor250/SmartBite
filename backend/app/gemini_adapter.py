"""REST-адаптер Google Gemini для общего интерфейса генерации рецептов."""
from contextlib import contextmanager
import base64
import json
import os
import random
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .generation_runner import remaining_generation_seconds
from .recipe_schema import RECIPE_RESPONSE_SCHEMA
from .operation_metrics import provider_call, provider_attempt, provider_usage
from .provider_http import proxy_opener
from .observability import generator_logger, request_id_context
from .provider_response import ProviderResponseError


DEFAULT_MODEL = "gemini-3.5-flash-lite"
REQUEST_TIMEOUT_SECONDS = 25
MAX_PROVIDER_RESPONSE_BYTES = 100_000
_USAGE_FIELDS = ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount", "totalTokenCount")
_RESPONSE_RECOVERY_INSTRUCTION = (
    "\n\nПредыдущая попытка не вернула завершённый JSON. Составь ответ заново целиком "
    "по той же схеме, кратко и без Markdown. Не продолжай предыдущий текст. "
    "Сохрани все исходные ограничения и необходимые ингредиенты и действия."
)

_BLOCKED_FINISH_REASONS = frozenset({
    "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
    "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION",
})
_PROMPT_BLOCK_REASONS = frozenset({"SAFETY", "OTHER", "BLOCKLIST", "PROHIBITED_CONTENT", "IMAGE_SAFETY"})


def _check_prompt_feedback(feedback: object) -> None:
    if feedback is None:
        return
    if not isinstance(feedback, dict):
        raise ProviderResponseError("provider_invalid_envelope")
    reason = feedback.get("blockReason")
    if reason in (None, "", "BLOCK_REASON_UNSPECIFIED"):
        return
    if not isinstance(reason, str):
        raise ProviderResponseError("provider_invalid_envelope")
    raise ProviderResponseError("provider_blocked" if reason in _PROMPT_BLOCK_REASONS else "provider_status_unknown")


def _check_finish_reason(finish: object) -> None:
    if finish in (None, "", "FINISH_REASON_UNSPECIFIED", "STOP"):
        return
    if not isinstance(finish, str):
        raise ProviderResponseError("provider_invalid_envelope")
    if finish in {"MAX_TOKENS", "CONTINUATION"}:
        raise ProviderResponseError("output_truncated")
    raise ProviderResponseError("provider_blocked" if finish in _BLOCKED_FINISH_REASONS else "provider_status_unknown")


def _text_from_parts(parts: object) -> str:
    if not isinstance(parts, list):
        raise ProviderResponseError("provider_invalid_envelope")
    output = []
    for part in parts:
        if not isinstance(part, dict):
            raise ProviderResponseError("provider_invalid_envelope")
        thought = part.get("thought", False)
        if not isinstance(thought, bool):
            raise ProviderResponseError("provider_invalid_envelope")
        if thought:
            # Служебный текст мыслей не является итоговым JSON рецепта.
            continue
        text = part.get("text")
        if text is not None:
            if not isinstance(text, str):
                raise ProviderResponseError("provider_invalid_envelope")
            output.append(text)
    result = "".join(output)
    if not result.strip():
        raise ProviderResponseError("provider_empty_text")
    return result


def _response_text(payload: object) -> str:
    """Различает завершённый JSON, усечение и отказ; не интерпретирует медицинские данные."""
    if not isinstance(payload, dict):
        raise ProviderResponseError("provider_invalid_envelope")
    _check_prompt_feedback(payload.get("promptFeedback"))
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ProviderResponseError("provider_no_candidate")
    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise ProviderResponseError("provider_invalid_envelope")
    _check_finish_reason(candidate.get("finishReason"))
    content = candidate.get("content", {})
    if not isinstance(content, dict):
        raise ProviderResponseError("provider_invalid_envelope")
    return _text_from_parts(content.get("parts", []))


def _record_response_usage(responses: list) -> None:
    """Суммирует известный расход попыток, не выдавая частичный расход за полный."""
    if not responses:
        return
    totals = {}
    incomplete = set()
    for metadata in responses:
        for field in _USAGE_FIELDS:
            value = metadata.get(field) if isinstance(metadata, dict) else None
            if type(value) is int and 0 <= value <= 2147483647:
                totals[field] = totals.get(field, 0) + value
            else:
                incomplete.add(field)
    provider_usage(totals, _USAGE_FIELDS, incomplete_fields=incomplete)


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

    def _read_response(self, request: Request, timeout: float) -> bytes:
        """Одна HTTP-попытка; общий бюджет и повторы принадлежат request_json."""
        with provider_attempt():
            with self._opener(request, timeout=timeout) as response:
                return response.read(MAX_PROVIDER_RESPONSE_BYTES + 1)

    def _request(self, system_instruction: str, input_json: str) -> Request:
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
        return Request(
            endpoint,
            data=json.dumps(request_body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": self._api_key},
            method="POST",
        )

    def request_photo_json(self, instruction: str, png: bytes, schema: dict, *, task: str = "products") -> str:
        """Одна попытка без истории и повторной отправки фотографии при ошибке."""
        try:
            task_text = "Перепиши значения КБЖУ с упаковки." if task == "label" else "Назови видимые продукты."
            request = self.for_schema(schema)._request(instruction, task_text)
            body = json.loads(request.data)
            body["contents"][0]["parts"].append({
                "inlineData": {"mimeType": "image/png", "data": base64.b64encode(png).decode("ascii")},
            })
            request.data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            timeout = min(REQUEST_TIMEOUT_SECONDS, remaining_generation_seconds())
            if timeout <= 0:
                raise TimeoutError
            raw = self._read_response(request, timeout)
            if len(raw) > MAX_PROVIDER_RESPONSE_BYTES:
                raise ValueError
            return _response_text(json.loads(raw))
        except HTTPError as error:
            error.close()
        except (URLError, OSError, ValueError, ProviderResponseError, RecursionError):
            pass
        raise RuntimeError("Не удалось распознать продукты на снимке.")

    def request_json(self, system_instruction: str, input_json: str) -> str:
        with self.recipe_session() as call:
            return call.request_json(system_instruction, input_json)

    @contextmanager
    def recipe_session(self):
        """Бюджет и учёт принадлежат конкретному вызову, не общему клиенту."""
        call = _GeminiCall(self)
        try:
            yield call
        finally:
            call.closed = True
            _record_response_usage(call.usage)


class _GeminiCall:
    """503, незавершённый JSON и исправление состава делят вторую попытку."""

    def __init__(self, client: GeminiRecipeJsonClient):
        self.client = client
        self.attempts = 0
        self.deadline = 0.0
        self.usage = []
        self.ready = False
        self.closed = False

    def _remaining(self) -> float:
        return min(self.deadline - time.monotonic(), remaining_generation_seconds())

    def can_correct(self) -> bool:
        return not self.closed and self.ready and self.attempts == 1 and self._remaining() > 0

    def request_json(self, system_instruction: str, input_json: str) -> str:
        if self.closed or (self.attempts and not self.can_correct()):
            raise RuntimeError("Gemini request attempts exhausted")
        request = self.client._request(system_instruction, input_json)
        if not self.attempts:
            provider_call()
            self.deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
        else:
            generator_logger.info(json.dumps({
                "event": "gemini_response_retry",
                "request_id": request_id_context.get(),
                "provider_reason": "ingredient_consistency",
                "attempt": 2,
            }, separators=(",", ":")))
        self.ready = False
        usage = self.usage
        try:
            while self.attempts < 2:
                attempt = self.attempts
                timeout = self._remaining() if attempt else min(REQUEST_TIMEOUT_SECONDS, remaining_generation_seconds())
                if timeout <= 0:
                    raise TimeoutError("Generation window closed")
                self.attempts += 1
                try:
                    raw_response = self.client._read_response(request, timeout)
                except HTTPError as error:
                    error.close()
                    if attempt != 0 or error.code != 503:
                        raise
                    delay = random.uniform(1.0, 1.5)
                    retry_after = error.headers.get("Retry-After", "") if error.headers else ""
                    if retry_after:
                        # Не повторяем раньше указанного срока. Дата требует ручного повтора.
                        if not retry_after.isascii() or not retry_after.isdigit():
                            raise
                        delay = max(delay, int(retry_after))
                    if self._remaining() <= delay:
                        raise
                    generator_logger.info(json.dumps({
                        "event": "gemini_request_retry",
                        "request_id": request_id_context.get(),
                        "provider_http_status": 503,
                        "attempt": 2,
                        "delay_ms": round(delay * 1000),
                    }, separators=(",", ":")))
                    if self._remaining() <= delay:
                        raise
                    time.sleep(delay)
                    if self._remaining() <= 0:
                        raise
                    continue

                # Успешный HTTP без корректной метаинформации не означает нулевой расход.
                usage.append(None)
                if len(raw_response) > MAX_PROVIDER_RESPONSE_BYTES:
                    raise ValueError("Gemini response is too large")
                payload = json.loads(raw_response)
                if isinstance(payload, dict):
                    usage[-1] = payload.get("usageMetadata")
                try:
                    text = _response_text(payload)
                    json.loads(text)
                    if attempt and self._remaining() <= 0:
                        raise TimeoutError("Generation window closed")
                    self.ready = True
                    return text
                except (ProviderResponseError, json.JSONDecodeError) as error:
                    if isinstance(error, ProviderResponseError):
                        if error.reason_code != "output_truncated":
                            raise
                        reason = error.reason_code
                    else:
                        reason = "invalid_json"
                    if attempt != 0 or self._remaining() <= 0:
                        raise
                    request = self.client._request(system_instruction + _RESPONSE_RECOVERY_INSTRUCTION, input_json)
                    generator_logger.info(json.dumps({
                        "event": "gemini_response_retry",
                        "request_id": request_id_context.get(),
                        "provider_reason": reason,
                        "attempt": 2,
                    }, separators=(",", ":")))
                    if self._remaining() <= 0:
                        raise
            raise RuntimeError("Gemini request attempts exhausted")
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
            raise RuntimeError("Gemini API request failed") from error


def create_client() -> GeminiRecipeJsonClient:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Задайте GEMINI_API_KEY для подключения Gemini API.")

    model = os.getenv("SMARTBITE_GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    proxy = os.getenv("SMARTBITE_GEMINI_PROXY_URL", "").strip()
    return GeminiRecipeJsonClient(api_key, model, proxy_opener(proxy) if proxy else urlopen)
