"""Изолированное соединение поставщика без изменения SMTP и остальных HTTP-клиентов."""
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener


def proxy_opener(value: str):
    """HTTP CONNECT сохраняет TLS до API; адрес прокси не попадает в ошибки."""
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError()
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError()
    except ValueError:
        raise ValueError("Некорректная настройка прокси поставщика.") from None
    return build_opener(ProxyHandler({"https": value})).open
