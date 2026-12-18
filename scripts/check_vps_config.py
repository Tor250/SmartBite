"""Проверяет конфигурацию VPS без запуска контейнеров и вывода секретов."""

import argparse
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]


def read_config(env_file):
    try:
        result = subprocess.run(
            ["docker", "compose", "--env-file", str(env_file), "-f",
             "compose.production.yaml", "config", "--format", "json"],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
    except OSError as error:
        raise ValueError("Не удалось запустить Docker Compose.") from error
    if result.returncode:
        raise ValueError("Compose не смог прочитать конфигурацию. Проверьте заполнение файла окружения.")
    try:
        config = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ValueError("Compose вернул некорректный формат конфигурации.") from error
    if not isinstance(config, dict):
        raise ValueError("Compose вернул некорректный формат конфигурации.")
    return config


def validate(config, *, allow_demo=False):
    errors = []
    services = config.get("services", {})
    if not {"db", "backend", "frontend", "proxy"}.issubset(services):
        return ["В конфигурации должны быть db, backend, frontend и proxy."]
    db = services["db"].get("environment", {})
    backend = services["backend"].get("environment", {})
    proxy = services["proxy"].get("environment", {})
    origin = proxy.get("PUBLIC_ORIGIN", "")
    try:
        url = urlsplit(origin)
        valid_origin = (
            url.scheme == "https" and url.hostname and "." in url.hostname
            and not url.username and not url.password and not url.path
            and not url.query and not url.fragment and not re.search(r"\s", origin)
            and (url.port is None or 1 <= url.port <= 65535)
        )
    except ValueError:
        valid_origin = False
    if not valid_origin:
        errors.append("PUBLIC_ORIGIN должен быть HTTPS-адресом домена без пути и завершающего слеша.")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", proxy.get("ACME_EMAIL", "")):
        errors.append("Заполните контактный ACME_EMAIL для сертификата.")
    frontend_origin = services["frontend"].get("build", {}).get("args", {}).get("NEXT_PUBLIC_API_URL")
    if frontend_origin not in ("", origin) or backend.get("SMARTBITE_CORS_ORIGINS") != origin:
        errors.append("Адреса frontend, API и Caddy должны совпадать.")

    password = db.get("POSTGRES_PASSWORD", "")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", password):
        errors.append("POSTGRES_PASSWORD должен содержать 64 случайных шестнадцатеричных символа.")
    expected_url = f"postgresql+psycopg://smartbite:{password}@db:5432/smartbite"
    if backend.get("DATABASE_URL") != expected_url:
        errors.append("Реквизиты DATABASE_URL не совпадают с настройками PostgreSQL.")
    secret = backend.get("SMARTBITE_EMAIL_CODE_SECRET", "")
    if len(secret.encode()) < 32 or secret == password:
        errors.append("Для кодов почты нужен отдельный случайный секрет длиной не менее 32 байт.")

    adapter = backend.get("SMARTBITE_GENERATOR_ADAPTER", "")
    if adapter == "app.qwen_adapter:create_client":
        has_generator = bool(backend.get("DASHSCOPE_API_KEY"))
    elif not adapter or adapter == "app.gemini_adapter:create_client":
        has_generator = bool(backend.get("GEMINI_API_KEY"))
    else:
        has_generator = True
    if not has_generator and not allow_demo:
        errors.append("Не настроен внешний генератор. Для изолированной проверки разрешён --allow-demo.")

    username = backend.get("SMARTBITE_SMTP_USERNAME", "")
    smtp_password = backend.get("SMARTBITE_SMTP_PASSWORD", "")
    if bool(username) != bool(smtp_password) or (not username and not allow_demo):
        errors.append("Для регистрации и восстановления заполните SMTP-логин и пароль приложения.")
    if username:
        try:
            smtp_port = int(backend.get("SMARTBITE_SMTP_PORT", ""))
        except (ValueError, TypeError):
            smtp_port = 0
        if not backend.get("SMARTBITE_SMTP_HOST") or not 1 <= smtp_port <= 65535:
            errors.append("Проверьте SMARTBITE_SMTP_HOST и SMARTBITE_SMTP_PORT.")
        if backend.get("SMARTBITE_SMTP_TLS") not in {"ssl", "starttls"}:
            errors.append("SMTP должен использовать ssl или starttls.")

    for name in ("db", "backend", "frontend"):
        if services[name].get("ports"):
            errors.append(f"Порт {name} не должен публиковаться на сервере.")
    if not config.get("networks", {}).get("data", {}).get("internal"):
        errors.append("Сеть data для PostgreSQL должна быть внутренней.")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.production")
    parser.add_argument("--allow-demo", action="store_true", help="Допустить тест без модели и SMTP")
    args = parser.parse_args(argv)
    try:
        errors = validate(read_config(Path(args.env_file).resolve()), allow_demo=args.allow_demo)
    except ValueError as error:
        print(str(error))
        return 1
    if errors:
        for error in errors:
            print(error)
        return 1
    print("Конфигурация VPS проверена. Секреты не выведены; запросы модели и письма не отправлены.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
