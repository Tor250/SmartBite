# Статический анализ сложности backend

18.12.2026 основной агент выполнил **Ruff 0.9.10** на VPS в одноразовом контейнере. Этот документ составлен по сохранённому JSON и сводке, без повторного запуска анализатора.

**Результат: exit code 1, 17 находок.** Это обнаруженный технический долг. Проверка не завершилась lint PASS; предупреждения не скрывались через || true и код автоматически не исправлялся.

| Правило | Находок |
| --- | ---: |
| C901 — цикломатическая сложность | 5 |
| PLR0912 — количество ветвей | 3 |
| PLR0913 — количество аргументов | 8 |
| PLR0915 — количество операторов | 1 |
| Всего | 17 |

## Точная команда выполненного запуска

~~~sh
docker run --rm \
  --name smartbite-quality-20261218 \
  --memory 256m \
  --pids-limit 64 \
  --cpus 1 \
  --mount 'type=bind,src=/home/smartbite/workspace/ПС2/smartbite-mvp/backend/app,dst=/analysis/app,readonly' \
  --workdir /analysis \
  --entrypoint sh \
  python:3.12-slim \
  -ec 'python -m pip install --disable-pip-version-check --no-cache-dir --quiet --target /tmp/smartbite-quality-tool ruff==0.9.10; PYTHONPATH=/tmp/smartbite-quality-tool python -m ruff --version >&2; PYTHONPATH=/tmp/smartbite-quality-tool python -m ruff check --isolated --no-cache --select C901,PLR0912,PLR0913,PLR0915 --output-format json app'
~~~

Команда запускалась через subprocess.run с capture_output=True, text=True и timeout=180. stdout сохранён как JSON, stderr — отдельно; returncode записан в сводке. Ruff устанавливался в /tmp одноразового контейнера. Исходники app подключались read-only; флаг --fix не использовался. Программы на Mac и зависимости приложения этой проверкой не устанавливались.

stderr фиксирует Python-образ с digest sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 и строку ruff 0.9.10. В исторической команде использовался tag python:3.12-slim; при повторении tag может указывать на другой образ. Сама версия Ruff закреплена.

## Конкретные результаты

Пути /analysis/app из JSON соответствуют backend/app в репозитории. Строки относятся к снимку исходников во время анализа.

| Место | Результат анализатора |
| --- | --- |
| backend/app/application/recipes.py:72, generate_recipe | C901: 30 > 10; PLR0912: 29 > 12; PLR0915: 76 > 50 |
| backend/app/email_codes.py:93 | PLR0913: 8 аргументов > 5 |
| backend/app/generator.py:261, _parse_recipe | C901: 22 > 10; PLR0912: 21 > 12 |
| backend/app/main.py:428, admin_operations | PLR0913: 6 аргументов > 5 |
| backend/app/main.py:718, paged_recipes | PLR0913: 14 аргументов > 5 |
| backend/app/nutrition.py:92, get | C901: 14 > 10; PLR0912: 13 > 12 |
| backend/app/operation_metrics.py:248 | PLR0913: 8 аргументов > 5 |
| backend/app/operation_report.py:181 | PLR0913: 6 аргументов > 5 |
| backend/app/product_input.py:69, parse_products | C901: 15 > 10 |
| backend/app/recipe_library.py:6, library_conditions | C901: 13 > 10; PLR0913: 8 аргументов > 5 |
| backend/app/recipe_review.py:25 и :34 | По одной PLR0913: 6 аргументов > 5 |

## Пределы проверки и дальнейшая работа

Проверялся только backend/app. Frontend, тесты, миграции, инфраструктура, зависимости, безопасность и соответствие бизнес-требованиям этим запуском не оценивались. --isolated отключал проектные настройки Ruff; использованы стандартные пороги выбранных четырёх правил. Полный набор правил Ruff не запускался.

Пороговые эвристики дают повод для разбора. Например, число аргументов HTTP-обработчика включает фильтры и зависимости FastAPI и само по себе не доказывает ошибку. Превышение сложности не подтверждает неверную генерацию или дефект проверки исключений. Код ради уменьшения числа предупреждений не менялся.

Конкретные задачи и безопасный план рефакторинга находятся в [реестре долга](TECH_DEBT.md). Сложность generate_recipe выделена отдельной задачей TD-04. Два наблюдения о Workspace и повторном преобразовании Recipe основаны на ручном чтении; этот backend-запуск Ruff их не обнаруживал и не проверял.

Артефакты на VPS:

- deploy/test-results/ruff-complexity.json — полный структурированный результат;
- deploy/test-results/ruff-complexity.stderr.log — версия и технический stderr;
- deploy/test-results/ruff-complexity-summary.json — exit code, числа по правилам, read-only и отсутствие исправлений.

Каталог test-results содержит журналы проверок, исключённые из Git. Для просмотра в репозитории достаточны этот отчёт и реестр; полные JSON сохраняются на VPS как доказательства запуска. Результаты функциональных тестов и установленного приложения приведены отдельно в [журнале выпуска](../deploy/CURRENT_RELEASE.md).
