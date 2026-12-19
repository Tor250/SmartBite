# Мониторинг SmartBite

Необязательный четвёртый Compose-файл: существующие PostgreSQL, backend, frontend, Caddy и egress не переопределяются. Мониторинг предназначен оператору VPS, не публикуется на домене приложения.

## Что запущено

PostgreSQL → отдельный read-only exporter → Prometheus → Grafana → SSH-туннель к private IP контейнера → localhost ноутбука.

- Exporter: тот же проверенный backend image, команда python -m app.metrics_exporter; только DATABASE_URL и технические Python-настройки, без ключей модели и SMTP. Порт 9108 не публикуется. Сети: monitoring и существующая data.
- Prometheus: один статический target metrics-exporter:9108, scrape каждые 30 с. Порт не публикуется; только внутренняя сеть monitoring. Срок хранения 7 дней, retention.size 512MB. Последний ограничивает блоки, но не весь размер тома с WAL/head; свободный диск нужно контролировать.
- Grafana OSS: без опубликованного порта, только internal monitoring; через SSH доступна на 127.0.0.1:13000 ноутбука, anonymous Viewer. Нет первоначального admin-пользователя, basic-login, signup или редактирования provisioned dashboard/datasource. Не подключайте существующий чужой том Grafana: отключение первоначального admin не удаляет прежние аккаунты.
- Все новые службы непривилегированные, read-only rootfs, cap_drop ALL, no-new-privileges; writable только собственные named volumes и ограниченный noexec tmpfs. Лимиты exporter 192m/0.25 CPU/64 PID, Prometheus 256m/0.5 CPU/64 PID, Grafana 256m/0.5 CPU/128 PID.
- Отчёты и labels не содержат email, текстов, рецептов, user/request/session ID. Не добавляйте их в exporter. Участие в счётчиках не зависит от настроек вкусов/истории.
- Dashboard не создаёт alerts. SMTP, внешняя телеметрия, обновления, маркетплейс и установка внешних plugins отключены. monitoring — internal сеть; у Grafana/Prometheus нет сети приложения или data.

Версии зафиксированы tag+OCI index digest в [images.lock.json](monitoring/images.lock.json). На 19.12.2026 проверены официальные stable Prometheus 3.17.0 и Grafana 13.4.0, digest тела registry manifest совпал с Docker-Content-Digest. Это проверка метаданных, не запуск образа и не обещание отсутствия уязвимостей. Используется grafana/grafana, не архивируемая линия grafana-oss. Обновление версии/digest требует отдельного review и runtime-проверки.

Проверяемые первичные источники:
- [Prometheus download](https://prometheus.io/download/), [параметры хранения](https://prometheus.io/docs/prometheus/latest/storage/).
- [Grafana 13.4.0 release](https://github.com/grafana/grafana/releases/tag/v13.4.0), [официальный Docker guide](https://grafana.com/docs/grafana/latest/setup-grafana/configure-docker/).
- [Pinned Grafana defaults](https://github.com/grafana/grafana/blob/v13.4.0/conf/defaults.ini), [bootstrap default org отдельно от admin](https://github.com/grafana/grafana/blob/v13.4.0/pkg/services/sqlstore/sqlstore.go).

Grafana bootstrap создаёт собственный случайный application-secret в закрытом файле собственного тома; значение не печатается, не передаётся через env и не входит в репозиторий. Это не пароль и не admin-аккаунт. Не прикладывайте содержимое тома или resolved env к отчёту.

## Установка оператором

Ниже — действия оператора после review, проверок и выпуска совместимого backend. Сначала перенесите в /opt/smartbite только эти monitoring-файлы и scripts/monitoring_access.py. Убедитесь, что локально уже существует проверенный smartbite-backend:20261219-social-monitoring. Exporter обязан использовать тот же проверенный app-image: при следующем обновлении приложения согласованно обновляйте и его, не подставляйте latest.

Не печатайте .env.production или развёрнутую конфигурацию с её значениями. Команды не требуют изменения существующего env, нового admin email или пароля. DATABASE_URL подставляется Compose из штатной защищённой настройки.

Команды из /opt/smartbite (четвёртый файл отдельно не применяется):

~~~sh
docker compose --env-file .env.production -p smartbite \
  -f compose.production.yaml -f deploy/compose.egress.yaml \
  -f deploy/compose.release.yaml -f deploy/compose.monitoring.yaml \
  --profile monitoring config --quiet
~~~

После проверки image reference/digest оператор загружает только два закреплённых внешних образа:

~~~sh
docker compose --env-file .env.production -p smartbite \
  -f compose.production.yaml -f deploy/compose.egress.yaml \
  -f deploy/compose.release.yaml -f deploy/compose.monitoring.yaml \
  --profile monitoring pull prometheus grafana
~~~

Запустить только три новые службы, без сборки и пересоздания зависимостей:

~~~sh
docker compose --env-file .env.production -p smartbite \
  -f compose.production.yaml -f deploy/compose.egress.yaml \
  -f deploy/compose.release.yaml -f deploy/compose.monitoring.yaml \
  --profile monitoring up -d --no-deps --no-build metrics-exporter prometheus grafana
~~~

Проверить контейнеры, фактические image ID/digest, лимиты, сети и отсутствие опубликованных портов. IDs PostgreSQL/Caddy/egress не должны измениться. Отдельно проверить /health, /ready и Prometheus target из внутреннего окружения, datasource health и provisioned dashboard через Grafana API. Нужна также проверка JSON/PromQL и запросов панелей. Статические guards не заменяют эти runtime-проверки.

## Как открыть

Порты всех трёх служб не публикуются. В проверенном Docker internal-only сеть не дала рабочего localhost binding: PortBindings был задан, но host-порт не слушал. Не добавляйте внешнюю сеть, host-network, Caddy-маршрут или отдельный прокси ради обхода. Используется обычный SSH local-forward: SSH-сервер VPS соединяется с private IPv4 Grafana внутри bridge-сети.

На VPS после запуска мониторинга выполните read-only помощник:

~~~sh
python3 /opt/smartbite/scripts/monitoring_access.py --ssh-host smartbite-vps
~~~

Он выбирает единственный running container с Compose labels project=smartbite/service=grafana на локальном Docker socket. Читает только явно выбранные metadata, без Config.Env/credential-файлов: проверяет healthy, закреплённый image/digest, readonly/caps/лимиты, отсутствие published ports и ровно одну internal smartbite_monitoring сеть. Docker-подкоманды ограничены 5 с, общий бюджет 10 с. Если состояние не подходит, команда завершится с закрытой ошибкой без сырого вывода Docker.

Выданную SSH-команду запустите в терминале НА MAC, с уже настроенным SSH-алиасом smartbite-vps. Она имеет вид (IPv4 ниже только пример, не фиксированный адрес):

~~~sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:13000:172.20.0.4:3000 smartbite-vps
~~~

Помощник только печатает команду: не запускает SSH, контейнеры, exec, сборку, Compose или изменения конфигурации. IP берётся заново; после пересоздания Grafana повторите помощник на VPS и перезапустите туннель. При коллизии локального порта сначала завершите прежний свой туннель, не меняйте адрес привязки на 0.0.0.0.

Адрес на ноутбуке: http://127.0.0.1:13000/ . Dashboard UID: smartbite-daily-snapshot; folder SmartBite. Логин и пароль не нужны. Для Host/root_url используется именно 127.0.0.1, не private IP в адресной строке. /api/health при hide_version=true показывает состояние БД без версии; версию проверяют по закреплённому image/digest, не включают её выдачу. Доступ к Docker/SSH и localhost имеют доверенные пользователи VPS/ноутбука; туннель не заменяет контроль доступа к машинам.

## Что показывают графики

Все smartbite_report_* — snapshot gauges периода today в Europe/Moscow, а не Prometheus counters. Постоянного label period нет: today задаётся семантикой exporter, не matcher в PromQL.

- Дневные значения сбрасываются в 00:00 МСК; это видно после следующего scrape. Удаление аккаунта и очистка тоже могут уменьшить число. Не применять rate/increase и не суммировать точки графика.
- p50/p95 уже рассчитаны по серверному времени принятых запросов дня, в секундах. Это не квантиль отдельного ping и не квантили произвольного окна Grafana.
- HTTP 429/503 — ответы поставщиков, не HTTP-коды пользовательского API.
- Расход — только полученные usage-поля. Неизвестный null экспортёр опускает; график показывает «Нет данных», не 0. Поля токенов не складываются автоматически друг с другом, стоимость без тарифа не рассчитывается.
- Подтверждения показа, сохранения и оценки — объёмы разных действий по их времени, не конверсия одной группы. D7 не измерено.
- Prometheus не восстанавливает историю до начала сбора. Первый снимок может уже содержать сегодняшние события БД; прежних точек времени от этого не появляется.

Exporter обновляет снимок раз в 60 с, его worker ограничен 20 с; остановка службы получает 30 с. /metrics и /health показывают живой процесс; /ready возвращает 503 при ошибке/устаревшем снимке. Кэш не выдаёт вчерашний день и снимки старше 180 с.

Dashboard строже: business-панели требуют up==1, read_success==1 и snapshot_age_seconds<=120. Отказ чтения/устаревание не маскируются старым хорошим числом. Отдельные health-панели не гейтятся: видны scrape, ошибка чтения и возраст последнего успеха. up не является SLI доступности пользовательского API.

## Остановка и данные

Оператор может остановить только новые службы той же четырёхфайловой командой с окончанием:

~~~sh
--profile monitoring stop grafana prometheus metrics-exporter
~~~

Не выполнять down, down -v или remove-orphans ради выключения мониторинга. Два monitoring_* named volumes принадлежат только мониторингу; PostgreSQL database к ним не относится. Они не входят автоматически в резервную копию пользовательской PostgreSQL. Dashboard/provisioning восстанавливаются из Git, Prometheus хранит только собственные новые снимки.

Фактическое состояние: выпуск 20261219-social-monitoring установлен и verified. Закреплённые образы загружены, все три службы healthy, все PromQL-запросы и datasource/Viewer проверены сначала в собственном синтетическом окружении, затем на рабочем VPS. Настоящий SSH-forward с Mac открыл /api/health и dashboard с 15 панелями; проверочный туннель завершён. Доказательства — social-runtime-latest.json, social-production-acceptance.json и social-grafana-forward.json в deploy/test-results. Удалённый Actions/registry publish остаются отдельным незавершённым шагом; полный отчёт — CURRENT_RELEASE.md.
