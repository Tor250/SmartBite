# Архитектурные материалы

- [C4: контекст, контейнеры и компоненты](c4.md)
- [Целевая архитектура полного продукта](target-architecture.md)
- [REST-контракт OpenAPI](openapi.yaml)
- [Контракт JSON генератора рецептов](recipe-json-contract.md)
- [Модель данных](data-model.md)
- [Путь пользователя: подбор, книга и обмен](user-journey.md)
- [ADR-004: Gemini API](ADR-004-gemini-api.md)
- [ADR-001: модульный монолит](ADR-001-modular-monolith.md)
- [ADR-002: PostgreSQL](ADR-002-postgresql.md)
- [ADR-003: REST и синхронная генерация](ADR-003-rest-and-sync-generation.md)
- [ADR-005: подтверждение почты и восстановление пароля](ADR-005-email-verification.md)
- [ADR-006: доработка рецепта](ADR-006-recipe-refinement.md)
- [ADR-007: размещение на одном VPS](ADR-007-vps-deployment.md)
- [ADR-008: профиль питания и условия рецепта](ADR-008-profile-and-request-preferences.md)

В [C4-схеме](c4.md) описаны базовый сценарий и текущая структура backend. [Целевая архитектура](target-architecture.md) показывает дальнейшее развитие системы и связи между её основными частями.

- [ADR-009: личные страницы и дополнительная проверка](ADR-009-personal-area-and-review.md)
- [ADR-010: размещение данных и поставщики](ADR-010-data-location-and-providers.md)
- [ADR-011: расчёт КБЖУ](ADR-011-nutrition.md)
- [ADR-012: копии БД и проверка восстановления](ADR-012-database-backups.md)
- [Покрытие требований реализацией](requirements-coverage.md)

- [ADR-013: сложность рецепта и фильтры библиотеки](ADR-013-recipe-difficulty-and-filters.md)

- [ADR-014: технические метрики операций](ADR-014-operation-metrics.md)

- [ADR-015: события использования и подтверждение показа](ADR-015-product-activity.md).

- [ADR-016: пожелание сложности и статистика настроек](ADR-016-requested-difficulty-range.md).

- [ADR-017: уточнение продукта и поиск по синонимам](ADR-017-nutrition-choices.md).

- [ADR-018: ввод продуктов](ADR-018-product-text-input.md) — разбор свободного ввода и рецепт одним ответом модели с серверной проверкой исходных названий.

- [ADR-019: достоверный D7](ADR-019-retention.md) — предложенный дизайн, без выдуманного расчёта по неполной истории.

- [ADR-020: проверенные словоформы продуктов](ADR-020-reviewed-ingredient-spellings.md) — точные варианты существующих ингредиентов без расширения групп ограничений.

- [ADR-021: подбор из личной книги](ADR-021-book-recommendations.md) — объяснимые рекомендации с текущими исключениями и независимыми настройками.

- [ADR-022: общая статистика всех запросов и доступ оператора](ADR-022-all-request-statistics.md).

- [ADR-023: проект медицинских правил](ADR-023-clinical-rules.md) — первичные источники, экспертная проверка и явная неподдержка диагноза без активного правила; runtime не включён.

- [ADR-024: личная копия общей ссылки](ADR-024-shared-recipe-copies.md) — ограничения получателя, повтор операции и независимый жизненный цикл.
