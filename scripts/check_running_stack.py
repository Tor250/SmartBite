"""Проверяет изолированный запуск Compose без ключа ИИ и реальных писем."""

import argparse
import json
import re
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


def request(url, *, data=None, request_id="smartbite-docker-check"):
    body = json.dumps(data).encode() if data is not None else None
    req = Request(url, data=body, headers={
        "Content-Type": "application/json", "X-Request-ID": request_id,
    })
    try:
        response = urlopen(req, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.headers, response.read().decode("utf-8")


def check(api_url, web_url):
    status, headers, body = request(f"{api_url}/api/health")
    assert status == 200 and json.loads(body) == {"status": "ok"}, "API не готов"
    assert headers["X-Request-ID"] == "smartbite-docker-check", "Потерян идентификатор запроса"
    assert headers["Cache-Control"] == "no-store", "Ответ API допускает кеширование"
    assert headers.get("X-SmartBite-Generator") == "demo", "Проверка разрешена только с демонстрационным генератором; запросы рецептов не отправлены"

    assert request(f"{api_url}/docs")[0] == 200, "Swagger недоступен"
    status, _, body = request(f"{api_url}/openapi.json")
    assert status == 200 and "/api/auth/email/verify" in json.loads(body)["paths"], "Неверная спецификация API"

    status, _, body = request(f"{api_url}/api/v1/mvp/recipes/generate", data={"products": ["рис", "томат"]})
    assert status == 200, "Не работает основной сценарий генерации"
    recipe = json.loads(body)
    assert recipe["generator"] == "demo", "Проверку нужно запускать без ключей внешней модели"
    assert recipe["title"] and recipe["ingredients"] and recipe["steps"], "Ответ рецепта неполон"

    status, _, body = request(f"{api_url}/api/v1/recipes/refine", data={
        "scope": "clarify", "instruction": "Подробнее объясни приготовление",
        "source": {"mode": "from_products", "products": ["рис", "томат"]},
        "recipe": {key: recipe[key] for key in (
            "title", "ingredients", "steps", "preparation_time_minutes", "missing_products",
        )},
    })
    assert status == 200 and json.loads(body)["mode"] == "from_products", "Доработка потеряла исходный режим"

    status, _, _ = request(f"{api_url}/api/v1/mvp/recipes/generate", data={
        "products": ["рис", "томат"], "exclusions": ["рис"],
    })
    assert status == 422, "Не сработала проверка исключений"

    status, _, html = request(web_url)
    assert status == 200 and 'lang="ru"' in html, "Страница интерфейса недоступна"
    scripts = re.findall(r'<script[^>]+src="([^"]+)"', html)
    asset = next((path for path in scripts if "/_next/static/" in path), None)
    assert asset, "Страница не подключает JavaScript"
    status, headers, _ = request(urljoin(web_url, asset))
    assert status == 200 and "javascript" in headers.get_content_type(), "Не загружаются ресурсы интерфейса"
    assert "immutable" in headers.get("Cache-Control", ""), "Статические ресурсы запущены без production-кеша"
    print("Compose: API, Swagger, генерация, доработка, исключения, корреляция запросов, интерфейс и кеш ресурсов — успешно.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://localhost:8000")
    parser.add_argument("--web-url", default="http://localhost:3000")
    args = parser.parse_args()
    check(args.api_url.rstrip("/"), args.web_url.rstrip("/") + "/")
