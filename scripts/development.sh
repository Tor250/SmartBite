#!/bin/sh
# Запускается только в отдельной копии разработки, без рабочего окружения сайта.
set -eu
cd "$(dirname "$0")/.."

if [ ! -f .smartbite-development ] || [ -e .env.production ]; then
    echo "Нужна отдельная копия с .smartbite-development без .env.production." >&2
    exit 2
fi
exec 9>.smartbite-development.lock
flock -n 9 || { echo "Другой прогон ещё работает." >&2; exit 2; }
mkdir -p deploy/test-results

dc() {
    docker compose --env-file /dev/null -f deploy/compose.development.yaml "$@"
}
backend() {
    dc build sqlite-tests
    dc run --rm --no-deps sqlite-tests
    dc up -d --wait db-test
    dc run --rm postgres-tests
}
frontend() {
    dc build frontend-unit test-frontend
    dc run --rm --no-deps frontend-unit
}
browser() {
    dc build sqlite-tests test-frontend browser-tests
    dc up -d --wait test-api test-frontend test-proxy
    dc run --rm --no-deps browser-tests
    dc run --rm --no-deps browser-tests node browser-network.cjs
    dc run --rm --no-deps -e SMARTBITE_TEST_NETWORK_PROFILE=edge browser-tests node browser-network.cjs
}

case "${1:-all}" in
    all|backend|frontend|browser)
        trap 'dc down' EXIT
        case "${1:-all}" in
            all) backend; frontend; browser ;;
            backend) backend ;;
            frontend) frontend ;;
            browser) browser ;;
        esac
        ;;
    preview)
        dc build sqlite-tests test-frontend
        dc up -d --wait test-api test-frontend test-proxy
        echo "Тестовый интерфейс: SSH-туннель к 127.0.0.1:18080; модель и почта поддельные."
        ;;
    stop) dc down ;;
    status) dc ps ;;
    *) echo "Использование: sh scripts/development.sh [all|backend|frontend|browser|preview|stop|status]" >&2; exit 2 ;;
esac
