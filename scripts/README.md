# Проверка работающего приложения

## Контейнеры

`check_running_stack.py` проверяет уже запущенные backend и frontend в отдельном окружении без ключей внешней модели. Рабочий `.env` для этой проверки не используется.

```sh
docker compose --env-file /dev/null -p smartbite-smoke up --build -d --wait
python3 scripts/check_running_stack.py
docker compose --env-file /dev/null -p smartbite-smoke down -v
```

Последняя команда удаляет только тестовые тома проекта `smartbite-smoke`. Если порты 3000 и 8000 заняты, используйте отдельное Compose-окружение с другими портами и передайте их скрипту через `--api-url` и `--web-url`.

## Регистрация, книга и обмен в браузере

Нужны установленный Chrome и Node-модуль `playwright`. Если модуль доступен вне `frontend/node_modules`, укажите путь к нему через `SMARTBITE_PLAYWRIGHT_PATH`; путь к Chrome можно изменить через `SMARTBITE_CHROME_PATH`.

В одном терминале запустите из корня проекта:

```sh
cd backend
SMARTBITE_BROWSER_TESTS=1 python3 -m uvicorn browser_app:app --app-dir tests --host 127.0.0.1 --port 8011 --no-access-log
```

Тестовый сервер использует отдельную SQLite в памяти, демонстрационный генератор и поддельную почту. Ключи Gemini и SMTP не читаются из `.env`. Служебный маршрут получения синтетического кода находится только в `backend/tests/browser_app.py` и не входит в production-образ.

Соберите frontend и запустите его на порту 3001. Затем в другом терминале:

```sh
cd frontend
node tests/browser-flow.cjs
```

Сценарий перенаправляет запросы браузера с `http://localhost:8000` на тестовый сервер 8011. Он проверяет регистрацию, неверный код, подтверждение, генерацию, сохранение, отзыв, публичную ссылку, выход, восстановление, повторный вход, поиск, удаление и мобильную ночную расцветку. Тестовые аккаунты исчезают после остановки тестового сервера.

Адреса можно изменить через `SMARTBITE_TEST_WEB_URL`, `SMARTBITE_TEST_PROXY` и `SMARTBITE_TEST_API_ORIGIN`. Последняя переменная должна совпадать с адресом API, включённым в сборку frontend.

## Ошибки сети

В отдельном Compose-окружении без ключей ИИ запустите:

```sh
cd frontend
SMARTBITE_TEST_WEB_URL=http://localhost:3000 SMARTBITE_TEST_API_ORIGIN=http://localhost:8000 node tests/browser-network.cjs
```

Сценарий отправляет два запроса к демонстрационному генератору, эмулирует задержку 300 мс, ограниченную пропускную способность, обрыв связи и HTTP 503. Проверяет сохранение продуктов и предыдущего рецепта, повторную попытку и мобильную ширину 390 px. Реальную потерю пакетов на уровне сети этот сценарий не моделирует.

Оба браузерных скрипта сохраняют снимки в `/tmp/smartbite-browser-check`; каталог можно изменить через `SMARTBITE_TEST_SCREENSHOTS`.
