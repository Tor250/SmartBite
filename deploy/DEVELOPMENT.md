# Разработка на VPS

Codex работает на ноутбуке и выполняет команды через SSH. Код, зависимости, Docker, базы и браузерные проверки находятся на VPS. Установка Codex CLI на сервер не требуется.

## Каталоги

| Каталог | Назначение |
| --- | --- |
| `/opt/smartbite` | Работающее приложение и закрытый `.env.production` |
| `/home/smartbite/workspace/ПС2/smartbite-mvp` | Отдельная Git-копия для разработки |
| `/home/smartbite/workspace/ПС2` | Документы, презентации и контекст проекта |
| `deploy/test-results` в копии разработки | Снимки браузерных проверок |
| `/home/smartbite/.config/smartbite-egress/config.json` | Закрытая конфигурация исходящего прокси Gemini |

Рабочая PostgreSQL хранится в постоянном Docker-томе проекта `smartbite`. Тесты используют проект `smartbite-dev-checks`, отдельную PostgreSQL в tmpfs и SQLite в памяти или временном файле. Тестовый проект не читает рабочий env и не подключён к сетям рабочего приложения.

## Подключение с ноутбука

В `~/.ssh/config` добавляется отдельный хост:

```sshconfig
Host smartbite-vps
    HostName 212.8.229.47
    User smartbite
    IdentityFile ~/.ssh/smartbite_vps
    IdentitiesOnly yes
    UserKnownHostsFile ~/.ssh/smartbite_known_hosts
    StrictHostKeyChecking yes
    ServerAliveInterval 30
    ServerAliveCountMax 3
```

Ключ и сохранённый `known_hosts` переносятся отдельно от репозитория. На Linux/macOS права приватного ключа — 0600, каталога `~/.ssh` — 0700. Для проверки:

```sh
ssh smartbite-vps 'hostname; id -un; docker version --format "{{.Server.Version}}"'
```

В новой локальной сессии Codex нужно указать эту схему работы и путь рабочей копии. Файлы редактируются на VPS, тесты также запускаются там. Локальный архив остаётся резервной копией материалов.

## Проверки

На сервере:

```sh
cd /home/smartbite/workspace/ПС2/smartbite-mvp
sh scripts/development.sh all
```

Проверки выполняются последовательно: SQLite, миграции и тесты PostgreSQL, сборка и unit-тесты frontend, браузерный пользовательский путь, 3G и EDGE. Последние два сценария моделируют задержку, ограничение скорости и ошибки; случайная потеря пакетов не моделируется. Gemini, SMTP и реальная база в этих сценариях не используются.

Отдельные команды: `backend`, `frontend`, `browser`, `status`, `preview`, `stop`. Скрипт требует маркер `.smartbite-development`, отказывается работать рядом с `.env.production` и блокирует параллельный запуск другого прогона. После обычного прогона тестовые контейнеры останавливаются; рабочий сайт сохраняется.

Для длительного запуска без зависимости от SSH-соединения:

```sh
nohup sh scripts/development.sh all > ~/development-checks.log 2>&1 < /dev/null &
tail -f ~/development-checks.log
```

## Открытие интерфейса

Запусти `sh scripts/development.sh preview`. Затем на ноутбуке открой туннель:

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:3003:127.0.0.1:18080 smartbite-vps
```

Тестовый интерфейс доступен на `http://localhost:3003`, Swagger — на `http://localhost:3003/docs`. В нём поддельная модель и почта. Данные исчезают при остановке тестового API. Код тестового письма доступен только на этом изолированном стенде через `/__tests/mail/{email}/{purpose}`.

До включения публичного HTTPS рабочий предпросмотр доступен через другой туннель:

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:3002:127.0.0.1:8080 smartbite-vps
```

Адрес — `http://localhost:3002`. После перехода на публичную конфигурацию используется `https://mysmartbite.ru`; порт предпросмотра рабочего приложения больше не нужен.

Браузерный контейнер использует Chromium из закреплённого образа Playwright и сетевое пространство тестового Caddy. Интерфейс открывается на `http://localhost`, где доступны браузерные API secure context. Настройки рабочего браузера не меняются.

## Git и выпуск

Перед началом — `git status` и чтение `AGENTS.md`, `PRODUCT_PLAN.md`. Изменения проходят проверки в рабочей копии, затем фиксируются и отдельно переносятся в `/opt/smartbite`. Тестовый скрипт не обновляет рабочее приложение. GitHub Actions остаётся с ручным запуском.

Для доступа VPS на запись в GitHub подготовлен отдельный ключ `~/.ssh/smartbite_github`; его публичную часть нужно добавить в **Tor250/SmartBite → Settings → Deploy keys** с разрешением записи. Приватный ключ остаётся на VPS. До добавления ключа можно читать публичный репозиторий по HTTPS, а commit и тесты работают локально на VPS.
