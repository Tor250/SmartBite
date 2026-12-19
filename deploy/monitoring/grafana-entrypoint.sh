#!/bin/sh
# Только собственный том Grafana. Секрет не печатается и не попадает в Git/env.
set -eu
umask 077
secret_file=/var/lib/grafana/.smartbite-secret
if [ -L "$secret_file" ]; then
    printf 'Недопустимый путь секрета Grafana.\n' >&2
    exit 1
fi
if [ ! -e "$secret_file" ]; then
    grafana_key=$(dd if=/dev/urandom bs=32 count=1 2>/dev/null | base64)
    if [ "$(printf '%s' "$grafana_key" | wc -c)" -ne 44 ]; then
        printf 'Не удалось создать секрет Grafana.\n' >&2
        exit 1
    fi
    (set -C; printf '%s\n' "$grafana_key" > "$secret_file")
    unset grafana_key
fi
if [ ! -f "$secret_file" ] || [ "$(wc -c < "$secret_file")" -ne 45 ]; then
    printf 'Недопустимый файл секрета Grafana.\n' >&2
    exit 1
fi
chmod 600 "$secret_file"
exec /run.sh
