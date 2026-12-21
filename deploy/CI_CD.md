# CI/CD SmartBite

**Production только через GitHub CD.** В выпуск входит законченный проверенный объём после PR и обязательных проверок; оператор запускает публикацию/deploy и подтверждает production. Прямые VPS/локальные выкладки и ручной вызов release-скриптов вне CI не используются. Экспериментальная функция в отдельной ветке не считается готовой к выпуску.

**Выбор автора от 19.12.2026:** для сдачи подходит **GitHub Actions**, основной репозиторий — `Tor250/SmartBite`. GitLab-конфигурация остаётся резервной; перенос проекта и подключение GitLab не нужны. По решению автора от 20.12 обычные проверки GitHub запускаются автоматически на push любой ветки. Публикация образов и production-деплой остаются отдельными ручными действиями.

## Действующая цепочка

Каждый push ветки запускает validate-inputs, lint, backend/миграции и frontend. Отдельный pull_request-триггер не дублирует этот прогон. Дополнительная цепочка по workflow_dispatch:

`допуск входов → lint + backend/миграции + frontend → сборка → синтетический стенд → публикация digest → отдельный допуск production → VPS`.

GitHub workflow называется **SmartBite checks**. Проверенный [CI/CD 50666905782, попытка 2](https://github.com/Tor250/SmartBite/actions/runs/50666905782) на main `76134d544ae1ceaac85d4cec876836ba3e4f0ea6` завершился SUCCESS всех шести jobs: проверка параметров, lint, backend/миграции, frontend, контейнеры с публикацией и production-деплой. Оба GHCR-пакета доступны без авторизации. Доставка дополнительно проверена на VPS; точные digest и квитанция — в [CURRENT_RELEASE.md](CURRENT_RELEASE.md). `.gitlab-ci.yml` остаётся резервной ручной конфигурацией; внешний GitLab-проект не создавался.

## Что требует учебное задание

В ведомости, лист «Модуль 4.2», указаны репозиторий с CI/CD, деплой и тесты, дедлайн **20.12.2026**. Платформа там не задана. На слайде 23 презентации «CI CD в GitLab изнутри» требования конкретнее:

1. Перенести шаблон Python/Go как `.gitlab-ci.yml` в проект.
2. Добиться зелёных `lint` и `test`.
3. Получить образ с тегом коммита в Container Registry, через MR и с **Pipelines must succeed**.
4. Сдать ссылку на зелёный pipeline и на образ в Registry.

Слайд описывает GitLab-вариант, но для этой сдачи автор подтвердил GitHub Actions. Используется текущий репозиторий, а сдача подтверждается настоящими ссылками на успешный Actions run и образы того же коммита. Внешняя регистрация GitLab-проекта не нужна. Обычный GitHub CI включён в конфигурацию push; резервный GitLab остаётся ручным.

## Проверки и артефакты

- `lint`: Ruff **0.11.13** с явно заданными критическими правилами `E9,F63,F7,F82`. Это проверка синтаксиса/критических ошибок, а не полный Ruff или проверка сложности `C901`. Известные замечания по сложности остаются долгом; положительный результат этого gate их не закрывает. Отдельно проверяются контракты CI/CD без реальных Docker/SSH.
- `test-and-migrations` / GitLab `test`: Python 3.12, установка `backend/requirements-dev.txt`, новая PostgreSQL 17 с синтетическим паролем, `alembic upgrade head`, `alembic check`, полный pytest с прежним порогом покрытия **90%**. SQLite-проверки работают через существующие фикстуры.
- `web-build`: Node 22, `npm ci`, unit-тесты, аудит runtime-зависимостей, production-сборка. Браузер/Playwright не запускаются.
- `container-images` / `build-images`: чистый checkout коммита (без изменённых/неотслеживаемых файлов), прежняя проверка `check_vps_config.py --allow-demo` на синтетических настройках, отдельная сборка backend/frontend, метка полного SHA, пустой публичный API URL frontend для same-origin через Caddy. Поднимаются **эти же образы**, без повторной сборки, в уникальном синтетическом Compose-проекте. Проверяются совпадение image ID, схема PostgreSQL, API/Swagger, демо-рецепт/доработка/исключения, HTTP интерфейса и статические ресурсы. Штатный backup-скрипт проверяет восстановление синтетической БД. Стенд удаляется после обычного выхода, production volumes не используются.
- `ci-artifacts/images.json`: SHA исходников, результат smoke, локальные image ID, статус публикации, а после push - точные `registry/project/service@sha256:...`. Секретов и дампов здесь нет.
- Backend JUnit и Cobertura XML сохраняются даже при падении pytest; артефакты живут 7 дней, манифест образов - 30 дней. Кэш pip/npm только ускоряет установку и не заменяет артефакты.

При ошибке возвращается ненулевой код. Логи Docker/SSH намеренно не выгружаются целиком: там могут оказаться чувствительные сведения. Само приложение не тестируется на production PostgreSQL, SMTP или Gemini.

## Автоматические проверки и ручной выпуск в GitHub Actions

Файл: `.github/workflows/checks.yml`. Push любой ветки запускает четыре обычные проверки; tag-push не включён. Для обычного CI кнопку нажимать не нужно. Для контейнерного smoke, публикации или production оператор:

1. Выбирает проверенную ветку и коммит для дополнительного запуска.
2. Открывает репозиторий `Tor250/SmartBite`, **Actions → SmartBite checks → Run workflow**.
3. Для дополнительной проверки контейнеров включает `containers`; обычные проверки также выполнятся.
4. Для публикации запускает на основной ветке с `publish_images=true`. Проверка контейнеров включится автоматически. У `GITHUB_TOKEN` в этой задаче только `contents:read` и `packages:write`.
5. Для production дополнительно включает `deploy_production=true` и вводит `deployment_confirmation=DEPLOY`. Это не обходит допуск окружения: задача ждёт разрешения **production**.

Перед первым deploy оператор в GitHub **Environments → production** задаёт permitted/default branch, required reviewers (если тариф репозитория поддерживает), переменную `SMARTBITE_DEPLOY_HOST=212.8.229.47`, секреты `SMARTBITE_DEPLOY_SSH_KEY` и `SMARTBITE_DEPLOY_KNOWN_HOSTS`. Содержимое ключа/known_hosts добавляется через защищённые настройки, не в код/чат. Host key должен быть заранее проверен; `StrictHostKeyChecking=no` и слепой `ssh-keyscan` не применяются. Нужен отдельный SSH-ключ пользователя `smartbite`, не пользовательский ключ разработчика. Доступ в Docker эквивалентен высоким правам, поэтому допуск production и основная ветка обязательны.

Опубликованные имена: `ghcr.io/tor250/smartbite/backend:<полный-SHA>` и `.../frontend:<полный-SHA>`. Выпуск использует **digest**, не `latest` и не плавающий тег. Публикация новых пакетов может требовать разрешить Actions доступ к пакетам в настройках GHCR; при ошибке прав workflow останавливается.

У Next.js `NEXT_PUBLIC_API_URL` встраивается в браузерный код при **сборке**. `ci_images.py` явно передаёт `--build-arg NEXT_PUBLIC_API_URL=`. В `frontend/app/api.ts` пустая строка сохраняется оператором `??`, поэтому `/api/...` идёт на тот же origin через Caddy. Пустая runtime-переменная не исправит уже собранный образ с `localhost`: нужен образ, изначально собранный для same-origin. После smoke и публикации на VPS передаётся именно его digest, без новой сборки.

## Ручной GitLab

Это резервная конфигурация проекта. Для текущего production применяется только GitHub CD; описанный ниже исторический GitLab deploy не является разрешённым способом выпуска. Подключать GitLab или запускать его deployment без нового решения автора нельзя.

Файл: `.gitlab-ci.yml`. `workflow:rules` разрешает только **Run pipeline** (`CI_PIPELINE_SOURCE=web`). Push и событие MR сами ничего не запускают. Для проверки MR оператор запускает pipeline вручную на его ветке; правила merge и требование MR-pipeline нужно проверить в настройках выбранного проекта. Эта конфигурация не притворяется автоматически настроенным MR check.

- Обычный ручной pipeline запускает lint, тесты/миграции и frontend.
- На основной ветке `PUBLISH_IMAGES=true` включает Docker build, синтетический smoke и push в `$CI_REGISTRY_IMAGE/backend:<полный-SHA>` и `/frontend:<полный-SHA>`.
- `DEPLOY_PRODUCTION=true` плюс `DEPLOYMENT_CONFIRMATION=DEPLOY` добавляет ещё одну **ручную** задачу `release-production`.
- Container Registry - стандартный `registry.gitlab.com`. Для self-managed GitLab потребуется отдельное согласованное расширение разрешённых registry в скриптах.
- Для smoke Caddyfile копируется в минимальный build-context временного локального proxy-образа. Его volumes сбрасываются только в CI override: daemon DinD не должен видеть путь job-checkout. Перед запуском проверяется effective Compose всех сервисов: любой bind mount останавливает проверку. Helper не публикуется, не идёт в production и удаляется после своего стенда; два образа приложения остаются теми же.
- Docker-in-Docker использует отдельный TLS daemon `docker:2376`; runner должен поддерживать соответствующий privileged service и общий каталог сертификатов. Не нужно регистрировать runner на рабочем VPS ради этого ДЗ. На runner, где dind не разрешён, build упадёт, а не начнёт использовать production Docker.
- Для production нужны protected environment **production**, protected основная ветка и masked/protected переменные `SMARTBITE_DEPLOY_HOST`, `SMARTBITE_DEPLOY_SSH_KEY`, `SMARTBITE_DEPLOY_KNOWN_HOSTS`. Это переменные типа **Variable**, не File: скрипт получает секреты из env. Временный `$CI_REGISTRY_PASSWORD` передаётся только в stdin и хранится в уникальном временном Docker config на время pull.

Включение **Pipelines must succeed**, правила защищённой ветки/MR и доступ к registry выполняет оператор. CI сам эти настройки не меняет.

## Безопасность production-выпуска

`ci_deploy.py` проверяет SHA манифеста, положительный результат smoke/публикации, разрешение основной ветки и буквальное подтверждение `DEPLOY`. Данные выпуска передаются по SSH, ключи не попадают в аргументы/артефакты. На VPS `ci_release.py`:

1. Принимает только `/opt/smartbite`, два образа одного проекта, полные digest и уникальный ID запуска.
2. Берёт отдельный lock; незавершённый `deploy/ci-runs/active.json` блокирует любой новый выпуск до ручной проверки, даже с новым ID.
3. Проверяет готовность существующих сервисов и наличие **всех трёх** конфигураций: `compose.production.yaml`, `deploy/compose.egress.yaml`, `deploy/compose.release.yaml`.
4. Сохраняет прежний release YAML и ID инфраструктурных контейнеров. Другие секции release, включая mount Caddy, сохраняются.
5. Загружает точные digest. Создаёт штатную копию PostgreSQL и допускает продолжение только после успешного полного восстановления копии.
6. Повторно проверяет, не изменились ли контейнеры/манифест другим выпуском. Для base, egress, release, env и backup-скрипта сравнивает identity `lstat` с началом операции (dev/ino/size/mtime/ctime/mode/uid/gid), отвергает симлинки. Содержимое env не читается и не хешируется, metadata не журналируется. Меняет **только image двух приложений** и выполняет `up -d --no-build --no-deps --wait backend frontend` с теми же тремя Compose-файлами.
7. Проверяет миграции, image ID, HTTPS health и неизменность контейнеров PostgreSQL/Caddy/Xray. Не отправляет письма и не вызывает генератор.

Реквизиты production env скрипт не читает и не выводит: их подставляет только штатный Compose. Рабочие данные и дампы в CI не передаются. Пароль registry не сохраняется в journal. Для разбора YAML на VPS нужен уже установленный `python3-yaml`; скрипт отказывается начинать при его отсутствии. Браузер и новые программы на Mac не нужны.

Это Compose-выпуск двух сервисов, а не обещание zero downtime. Миграция backend применяется перед запуском API; совместимость схемы и прежнего приложения проверяют до допуска.

## Ошибка, неизвестный исход и откат

Journal хранится на VPS: `/opt/smartbite/deploy/ci-runs/<ID>.json`, активный указатель - `active.json`, прежний YAML - `<ID>.previous-release.yaml`. ID GitHub: run ID + attempt; GitLab: pipeline ID + job ID. Статусы: preflight, pull, backup, applying, verifying, completed. Пути не содержат секретов, тела БД не выводятся.

После timeout/потери SSH **не нажимать Retry вслепую**. Оператор сначала проверяет journal, состояние/образы двух приложений и контейнеры инфраструктуры. Незавершённый active journal сохраняет блокировку новых выпусков. После установленного исхода оператор может архивировать именно этот `active.json` под новым точным именем, сохранив исходный `<ID>.json`; затем дать новый явный допуск. Не удалять каталог journal и не сбрасывать блокировку, пока прежний процесс ещё работает.

Автоматического отката приложения или Alembic downgrade нет. Для восстановления готовится совместимое исправление либо возврат кода отдельным PR в main с сохранением применённой истории миграций, затем выполняется тот же GitHub CI/CD и approval. Перед выпуском проверяется совместимость схемы и данных. Прежний release YAML и dump используются как материалы диагностики и отдельного плана восстановления; наличие копии не разрешает ручную выкладку или стирание рабочей БД. Существующий CD не выполняет восстановление production-данных и не должен применяться для него вслепую.

## Что отдать преподавателю

После реального разрешённого прогона оператор сохраняет:

1. Ссылку на репозиторий/PR или MR с YAML и скриптами.
2. Ссылку на **реальный зелёный** run/pipeline того же коммита, с видимыми lint/test/build.
3. Ссылки на оба пакета GHCR либо Container Registry, SHA-тег и `images.json` с digest.
4. При необходимости - журнал разрешённого deployment и рабочий HTTPS health. Не отдавать ключи, env, дампы или закрытые журналы.

Без фактического запуска пункты 2-4 не отмечать выполненными. GitHub- и GitLab-ссылки не взаимозаменяемы без согласования с преподавателем.


### Независимо подтверждённый ручной GitHub Actions — 20.12.2026

[Run 50464421800](https://github.com/Tor250/SmartBite/actions/runs/50464421800), workflow_dispatch, 19.12.2026 08:18–08:22 UTC, commit 9beebe8af0675b486f96a2b5d9fac1a621337d7d: validate-inputs, lint, test-and-migrations, web-build и container-images — SUCCESS; deploy-production — SKIPPED. Через публичный API подтверждены артефакты smartbite-images (17300830581, 402 bytes) и backend-test-reports (17300212322). Это свидетельство проверки контейнеров; не доказательство публикации образов или production deploy. Новые feedback-изменения к этому запуску не относятся; агент Actions не запускает.


### Автоматизация обычных проверок — 20.12.2026

Параметры inputs есть только у ручного запуска, поэтому на push флаги получают false, а подтверждение — пустую строку. container-images и deploy-production дополнительно требуют событие workflow_dispatch; автоматический CI не публикует образы и не меняет VPS. Прежние проверки ветки, DEPLOY и production environment сохранены.

Намеренно красный [run 50646645867](https://github.com/Tor250/SmartBite/actions/runs/50646645867) на f0874554 завершился ошибкой pytest; validate-inputs, lint и web-build прошли. После исправления точного подтверждения DEPLOY автоматический [GREEN 50650197312](https://github.com/Tor250/SmartBite/actions/runs/50650197312) прошёл четыре обычные проверки. PR #1 объединён. Публикация и CD подтверждены отдельным запуском 50666905782, попытка 2.

## Ссылки для сдачи и результат

- [Репозиторий](https://github.com/Tor250/SmartBite), [PR #1 — CI](https://github.com/Tor250/SmartBite/pull/1), [PR #2 — приложение](https://github.com/Tor250/SmartBite/pull/2).
- [Успешный CI/CD](https://github.com/Tor250/SmartBite/actions/runs/50666905782), попытка 2, main `76134d544ae1ceaac85d4cec876836ba3e4f0ea6`.
- [Backend GHCR](https://github.com/Tor250/SmartBite/pkgs/container/smartbite%2Fbackend) и [Frontend GHCR](https://github.com/Tor250/SmartBite/pkgs/container/smartbite%2Ffrontend); тег обоих — полный SHA.
- [Приложение](https://mysmartbite.ru). Журнал `/opt/smartbite/deploy/ci-runs/50666905782-2.json` завершён, дополнительная приёмка verified.

Первая попытка упала на backend docker push, причина не установлена: raw stderr был подавлен. Repository уже имел Admin в Manage Actions access. Повтор оператора успешно опубликовал тот же SHA без кодовых изменений. Независимая ветка диагностических кодов registry в main не объединена и не используется как объяснение этого успеха.
