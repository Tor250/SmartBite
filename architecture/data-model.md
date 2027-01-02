# Модель данных SmartBite

## Эксперимент: недельные планы аккаунта

В `exp/week-account-20270102` добавлены `week_plans` (владелец, понедельник, версия) и `week_plan_entries` (позиция, ссылка на рецепт, количество, готовность). Пара владелец/неделя уникальна; позиция зависит от составного ключа план/приём пищи. Состав и исходный запрос не дублируются. Удаление рецепта обнуляет ссылку, удаление аккаунта удаляет оба уровня плана. [ADR-040](ADR-040-account-week-plans.md) описывает REST, версии и миграцию.

```mermaid
erDiagram
    USERS ||--o{ WEEK_PLANS : owns
    WEEK_PLANS ||--o{ WEEK_PLAN_ENTRIES : contains
    RECIPES o|--o{ WEEK_PLAN_ENTRIES : refers_to
```

Демонстрационный сценарий `/mvp` работает без входа и базы данных: результат генерации не сохраняется. В основном интерфейсе и API есть регистрация и вход по электронной почте и паролю, история и книга рецептов; адрес подтверждается одноразовым кодом перед выдачей сессии. Локально по умолчанию используется SQLite, а Docker и CI запускают приложение с PostgreSQL.

Ниже отдельно описаны схема сохранённых данных, уже представленная в коде, и целевая связь, которая позволит нескольким пользователям добавлять один общий рецепт в свои книги.

## Текущая модель сохранённых данных

У сохранённого рецепта один владелец — пользователь, который его создал. Владелец может создать много рецептов. Публичная ссылка позволяет другим людям открыть рецепт, но приложение не записывает таких читателей и не добавляет рецепт в их книги. Сейчас книга хранится флагом `recipes.is_saved` у самого рецепта, поэтому сохранить его может только владелец.

```mermaid
erDiagram
    USERS ||--|| PROFILES : has
    PROFILES ||--o{ PROFILE_SETTINGS : contains
    USERS ||--o{ LOGIN_SESSIONS : opens
    USERS ||--o{ EMAIL_CODES : confirms
    USERS ||--o{ RECIPES : owns
    RECIPES ||--o{ RECIPE_INPUT_PRODUCTS : starts_with
    RECIPES ||--o{ RECIPE_INGREDIENTS : contains
    RECIPES ||--o{ RECIPE_STEPS : describes
    RECIPES ||--o{ RECIPE_MISSING_PRODUCTS : needs
    RECIPES ||--o{ RECIPE_REQUEST_SETTINGS : respects
    RECIPES ||--o{ RECIPE_EQUIPMENT : uses
    USERS ||--o{ RECIPE_RATINGS : leaves
    RECIPES ||--o| RECIPE_RATINGS : receives
    RECIPES ||--o| RECIPE_NUTRITION_SETTINGS : calculates
    RECIPE_NUTRITION_SETTINGS ||--o{ RECIPE_NUTRITION_ITEMS : contains
    USERS ||--o{ USAGE_EVENTS : generates

    USERS {
        int id PK
        string email UK
        string password_salt
        string password_hash
        datetime created_at
        datetime email_verified_at
    }
    EMAIL_CODES {
        string email PK,FK
        string purpose PK
        string digest
        string issue_id
        int revision
        datetime created_at
        datetime expires_at
        string delivery_status
        int failed_attempts
        datetime consumed_at
    }
    PROFILES {
        int id PK
        int user_id FK,UK
        bool use_preferences
        bool learn_from_feedback
        bool collect_statistics
        bool save_history
        bool ai_review_enabled
        bool share_health_context
        string provider
    }
    PROFILE_SETTINGS {
        int profile_id PK,FK
        string kind PK
        int position PK
        string value
    }
    LOGIN_SESSIONS {
        int id PK
        int user_id FK
        string token_hash UK
        datetime expires_at
        datetime created_at
    }
    RECIPES {
        int id PK
        int user_id FK
        string mode
        bool is_saved
        string provider
        string review_status
        string share_token UK
        string description
        string title
        int preparation_time_minutes
        int requested_difficulty
        int estimated_difficulty
        int personal_difficulty
        string request_context
        int parent_recipe_id FK
        datetime created_at
    }
    RECIPE_REQUEST_SETTINGS {
        int recipe_id PK,FK
        string kind PK
        int position PK
        string value
    }
    RECIPE_EQUIPMENT {
        int recipe_id PK,FK
        int position PK
        string name
    }
    RECIPE_INPUT_PRODUCTS {
        int recipe_id PK,FK
        int position PK
        string name
    }
    RECIPE_INGREDIENTS {
        int recipe_id PK,FK
        int position PK
        string name
        string quantity
    }
    RECIPE_STEPS {
        int recipe_id PK,FK
        int position PK
        string instruction
        int duration_minutes
    }
    RECIPE_MISSING_PRODUCTS {
        int recipe_id PK,FK
        int position PK
        string name
    }
    RECIPE_RATINGS {
        int id PK
        int user_id FK
        int recipe_id FK
        bool suitable
        bool liked
        string review
        int taste_score
        int clarity_score
        datetime created_at
    }
    USAGE_EVENTS {
        int id PK
        int user_id FK
        string event_type
        datetime occurred_at
    }
```

## Таблицы и ключи

| Таблица | Назначение и ключи |
| --- | --- |
| `users` | Учётная запись. `id` — первичный ключ, `email` уникален; `email_verified_at` хранит время подтверждения адреса. |
| `email_codes` | Один актуальный выпуск на адрес и цель. Составной ключ `(email, purpose)`, внешний ключ на `users.email`. Хранятся HMAC-хеш, идентификатор выпуска, версия, срок, число попыток и статус. Записи удаляются вместе с аккаунтом. |
| `profiles` | Один профиль и независимые настройки персонализации/данных на пользователя. `provider` выбирает настроенного поставщика; `user_id` — внешний ключ и уникальный столбец. |
| `profile_settings` | По одному значению вкусов, исключений, аллергий, заболеваний или препаратов в строке. Первичный ключ: `(profile_id, kind, position)`; `kind` ограничен значениями `preference`, `exclusion`, `allergy`, `condition`, `medication`. Позиция сохраняет исходный порядок. |
| `login_sessions` | Сессии пользователя. Хранится хеш токена; `token_hash` уникален. |
| `recipes` | Основные атрибуты рецепта и его владелец. Время приготовления может отсутствовать. |
| `recipe_input_products` | Продукты, указанные для запроса. Ключ `(recipe_id, position)`. |
| `recipe_request_settings` | Разовые предпочтения и исключения исходного запроса. Ключ `(recipe_id, kind, position)`; используются при повторном открытии и доработке, независимо от текущего профиля. |
| `recipe_equipment` | Доступная для рецепта техника. Ключ `(recipe_id, position)`. |
| `recipe_ingredients` | Ингредиент и его количество. Ключ `(recipe_id, position)`; количество может отсутствовать. |
| `recipe_steps` | Текст шага и необязательная длительность. Ключ `(recipe_id, position)`. |
| `recipe_missing_products` | Продукты, которых не хватает для рецепта. Ключ `(recipe_id, position)`. |
| `recipe_ratings` | Оценка пригодности. Ограничение уникальности `(user_id, recipe_id)` оставляет одну актуальную оценку пользователя на рецепт. |
| `recipe_nutrition_settings` | Число порций для расчёта владельца. `recipe_id` — первичный и внешний ключ на рецепт. |
| `recipe_nutrition_items` | Уточнённая масса, выбранный продукт и снимок источника на момент расчёта. Ключ `(recipe_id, position)`, связь с настройками и соответствующим ингредиентом. Данные снимка не являются глобальным каталогом продуктов. |
| `usage_events` | Событие пользователя и время события; текст запроса и список продуктов здесь не хранятся. |

В дочерних таблицах `position` нумерует строки внутри владельца, чтобы при чтении восстановить порядок продуктов, ингредиентов и шагов. Удаление пользователя каскадно удаляет его профиль, сессии, рецепты и события; удаление рецепта — его дочерние строки и оценку.

## Целевая модель общей книги

Чтобы несколько пользователей могли сохранить один и тот же рецепт, книгу нужно связать с рецептами через отдельную таблицу. В ней одна строка означает, что конкретный пользователь добавил конкретный рецепт в свою книгу. Первичный ключ `(user_id, recipe_id)` не даст добавить один рецепт в книгу пользователя дважды. `recipes.user_id` при этом останется ссылкой на автора рецепта, а `is_saved` будет заменён таблицей связей.

```mermaid
erDiagram
    USERS ||--o{ RECIPE_BOOK_ENTRIES : saves
    RECIPES ||--o{ RECIPE_BOOK_ENTRIES : appears_in

    RECIPE_BOOK_ENTRIES {
        int user_id PK,FK
        int recipe_id PK,FK
        datetime saved_at
    }
```

`recipe_book_entries` — целевое изменение; в текущей базе этой таблицы нет. Публичная ссылка и добавление в личную книгу остаются разными действиями: ссылка даёт доступ к просмотру, а строка в `recipe_book_entries` фиксирует сохранение пользователем.

## Нормализация

Модель приведена к 3НФ. Значения списков разложены на отдельные строки: каждая ячейка хранит одно значение (1НФ). Составные ключи дочерних таблиц включают владельца и позицию, а остальные поля зависят от всего ключа (2НФ). В таблицах нет полей, зависящих от других неключевых полей; например, название и количество ингредиента хранятся в строке, идентифицируемой рецептом и позицией (3НФ). Данные профиля не дублируются в рецептах, а данные владельца не копируются в строки ингредиентов.

ORM сохраняет удобное для приложения представление: поля `input_products`, `ingredients`, `steps`, `missing_products`, `preferences` и `exclusions` читаются и записываются как обычные списки. Это преобразование выполняется между объектами приложения и нормализованными таблицами; в БД массивов JSON для них нет.

## Проверки и обновление

Миграция `d7c4a1e82b90` переносит существующие списки профиля и рецептов в дочерние таблицы, сохраняя значения и порядок. Автоматические интеграционные тесты проверяют миграцию вперёд и назад на SQLite. Отдельные тесты PostgreSQL запускаются в CI и проверяют сохранение, восстановление порядка и ограничения связей в целевой СУБД.

При выдаче и сохранении рецепта backend проверяет его ингредиенты по активным исключениям. В текущей модели книга и оценки принадлежат владельцу рецепта. Целевая таблица связей расширит книгу так, чтобы пользователь мог сохранить полученный по ссылке рецепт в своей коллекции.

Миграции `91dc2b790fa6`, `ab41d1b795c2` и `dc02510e2a38` добавляют настройки данных, оценки вкуса/понятности, цель кода `login` и поставщика. История использует составной индекс `(user_id, created_at, id)`. КБЖУ рассчитываются отдельно; таблиц сохранённых уточнений расчёта пока нет.

Миграция `57bd19a6c042` добавляет хранение уточнений КБЖУ без изменения существующих рецептов. Проверены обновление/откат на SQLite, совпадение метаданных Alembic с PostgreSQL и сохранение между отдельными сессиями. Личные уточнения не выдаются по публичной ссылке.

Сложность результата хранится отдельно от пожелания: estimated_difficulty — исходная оценка 1 легко — 5 сложно, personal_difficulty — необязательная поправка владельца. Старые записи остаются без оценки. В recipe_nutrition_settings.kcal_per_serving хранится производное полного сохранённого расчёта на заданное число порций; null означает отсутствие полного сохранённого расчёта.

operation_metrics хранит только технические показатели подбора, доработки и ИИ-проверки. Необязательный user_id используется для связности и каскадного удаления и не включается в административный ответ. Поле profiles.collect_statistics осталось наследием схемы и не управляет счётчиками (ADR-022). Индексы: occurred_at/id и user_id/occurred_at. Срок и размер хранения ограничены; содержимое запросов, рецептов и медицинского профиля в эту таблицу не входит.


## События использования

operation_metrics дополнена presentation_hash и presented_at для одноразового клиентского подтверждения. Хеш не экспортируется; старые записи не получают квитанции. product_activity содержит время, закрытый тип действия, численные оценки/признаки и внутренние FK пользователя/рецепта для удаления. Индексы по времени и владельцу; тексты и названия не копируются. Согласие и retention совпадают с техническими метриками. Миграция a61f04c37de2 не восстанавливает прошлые события.

Пожелание сложности также хранит необязательные requested_difficulty_min/max в recipes и difficulty_min/max в operation_metrics. Шкала этих пар 1 легко — 5 сложно; прежнее одиночное поле рецепта сохраняет обратную шкалу. Миграция b72e913a6d05 не извлекает диапазоны из комментариев.

## Повторяемое явное сохранение

recipe_import_operations хранит составной PK (user_id, key_hash), request_hash, nullable recipe_id и created_at. user_id ссылается на users с CASCADE, recipe_id — на recipes с SET NULL и отдельным индексом. Открытый ключ, share_token и тело запроса не сохраняются. Удалённая копия оставляет tombstone до удаления аккаунта; повтор не создаёт рецепт заново. Это служебная операция владельца, связь новой копии с приватным рецептом автора отсутствует.
