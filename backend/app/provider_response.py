"""Закрытые причины незавершённого ответа поставщика без исходного текста."""

PROVIDER_RESPONSE_REASONS = frozenset({
    "output_truncated", "provider_blocked", "provider_no_candidate",
    "provider_empty_text", "provider_invalid_envelope", "provider_status_unknown",
})


class ProviderResponseError(RuntimeError):
    """Не хранит исходный статус, сообщение поставщика или содержимое ответа."""

    def __init__(self, reason_code):
        self.reason_code = (
            reason_code if isinstance(reason_code, str) and reason_code in PROVIDER_RESPONSE_REASONS
            else "provider_invalid_envelope"
        )
        super().__init__("Поставщик не вернул завершённый ответ.")
