"""Серверная часть явного выпуска: копия БД, pull digest, замена двух образов."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from datetime import datetime, timezone


class ReleaseError(RuntimeError):
    pass


def validate(payload):
    """Отклоняет неподтверждённый или неоднозначный выпуск до записи/запуска Docker."""
    if payload.get("confirmation") != "DEPLOY":
        raise ReleaseError("Нужно отдельное подтверждение DEPLOY.")
    if payload.get("root") != "/opt/smartbite":
        raise ReleaseError("Разрешён только явно заданный каталог /opt/smartbite.")
    if not re.fullmatch(r"[0-9a-f]{40}", str(payload.get("revision", ""))):
        raise ReleaseError("Нужен полный SHA проверенного коммита.")
    if not re.fullmatch(r"[0-9]{1,20}-[0-9]{1,20}", str(payload.get("run", ""))):
        raise ReleaseError("Некорректный ID запуска.")
    images = payload.get("images")
    if not isinstance(images, dict) or set(images) != {"backend", "frontend"}:
        raise ReleaseError("Нужны ровно два образа: backend и frontend.")
    prefixes = []
    for service, image in images.items():
        match = re.fullmatch(r"((?:ghcr\.io|registry\.gitlab\.com)/[a-z0-9][a-z0-9._/-]*)/"
                             + service + r"@sha256:[0-9a-f]{64}", str(image))
        if not match or ".." in image:
            raise ReleaseError("Образы должны быть из одного проекта и закреплены digest.")
        prefixes.append(match.group(1))
    if len(set(prefixes)) != 1:
        raise ReleaseError("Backend и frontend должны принадлежать одному проекту реестра.")
    if payload.get("registry_host") != prefixes[0].split("/")[0]:
        raise ReleaseError("Авторизация реестра не соответствует образам.")


def atomic_write(path, data):
    """Атомарная замена одного точного файла; прежние snapshots не перезаписываются."""
    fd, temporary = tempfile.mkstemp(prefix=".ci-release-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as destination:
            destination.write(data)
            destination.flush()
            os.fsync(destination.fileno())
        os.replace(temporary, path)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()


def config_identities(root, required):
    """Снимает identity файлов без чтения env; отвергает подмену симлинком."""
    identities = {}
    for name in required:
        path = root / name
        try:
            for parent in path.parents:
                if parent.is_symlink():
                    raise ReleaseError("Каталог конфигурации заменён симлинком; выпуск остановлен.")
                if parent == root:
                    break
            metadata = path.lstat()
        except OSError as error:
            raise ReleaseError("Не подтверждены файлы конфигурации выпуска.") from error
        if not stat.S_ISREG(metadata.st_mode):
            raise ReleaseError("Конфигурация должна оставаться обычным файлом, не симлинком.")
        identities[name] = tuple(getattr(metadata, field) for field in (
            "st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_mode", "st_uid", "st_gid"))
    return identities


def release(payload):
    validate(payload)
    # Зависимость проверяется до изменения release-манифеста и до миграций.
    import yaml

    root = Path(payload["root"])
    required = ("compose.production.yaml", "deploy/compose.egress.yaml", "deploy/compose.release.yaml",
                "scripts/backup_database.py", ".env.production")
    initial_identities = config_identities(root, required)
    # Env не читается скриптом: его использует только штатный Docker Compose.
    lock_path = root / "deploy/.ci-release.lock"
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ReleaseError("Другой CI-выпуск ещё работает; не повторяйте запуск.") from error
        records = root / "deploy/ci-runs"
        records.mkdir(mode=0o700, exist_ok=True)
        active_path = records / "active.json"
        if active_path.exists():
            active = json.loads(active_path.read_text())
            if active.get("stage") != "completed" or active.get("attention_required"):
                raise ReleaseError("Предыдущий выпуск не подтверждён: сначала inspect и ручное снятие блокировки journal.")
        record_path = records / (payload["run"] + ".json")
        if record_path.exists():
            raise ReleaseError("ID уже использован: сначала проверьте его journal и состояние сервисов.")
        record = {"run": payload["run"], "revision": payload["revision"], "images": payload["images"],
                  "stage": "preflight", "started_at": datetime.now(timezone.utc).isoformat()}

        def persist(stage):
            record["stage"] = stage
            atomic_write(record_path, json.dumps(record, indent=2) + "\n")
            atomic_write(active_path, json.dumps(record, indent=2) + "\n")

        persist("preflight")
        with tempfile.TemporaryDirectory(prefix="smartbite-ci-registry-") as temporary:
            env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": temporary,
                   "DOCKER_CONFIG": temporary}
            compose = ["docker", "compose", "--env-file", ".env.production", "-p", "smartbite",
                       "-f", "compose.production.yaml", "-f", "deploy/compose.egress.yaml",
                       "-f", "deploy/compose.release.yaml"]

            def checked(command, *, data=None, timeout=120):
                try:
                    result = subprocess.run(command, cwd=root, env=env, input=data, capture_output=True,
                                            text=True, timeout=timeout, check=False)
                except (OSError, subprocess.TimeoutExpired) as error:
                    raise ReleaseError("Команда прервана; исход неизвестен. Сначала inspect текущего выпуска.") from error
                if result.returncode:
                    raise ReleaseError("Стадия не пройдена: " + record["stage"] + "; код " + str(result.returncode))
                return result.stdout.strip()

            try:
                services = set(checked(compose + ["config", "--services"]).splitlines())
                if not {"backend", "frontend", "db", "proxy", "gemini-egress"}.issubset(services):
                    raise ReleaseError("Не подтверждена прежняя схема, включая Gemini egress.")
                running = {}
                for name in ("backend", "frontend", "db", "proxy", "gemini-egress"):
                    container = checked(compose + ["ps", "-q", name])
                    if not re.fullmatch(r"[0-9a-f]{12,64}", container):
                        raise ReleaseError("Сервис отсутствует/неоднозначен: " + name)
                    raw = checked(["docker", "inspect", "--format", "{{json .State}}", container])
                    state = json.loads(raw)
                    if not state.get("Running") or state.get("Health", {}).get("Status", "healthy") != "healthy":
                        raise ReleaseError("До выпуска сервис не готов: " + name)
                    running[name] = {"container": container, "image": checked(
                        ["docker", "inspect", "--format", "{{.Image}}", container])}
                record["previous_services"] = running
                release_path = root / "deploy/compose.release.yaml"
                original = release_path.read_text()
                record["previous_compose_sha256"] = hashlib.sha256(original.encode()).hexdigest()
                config = yaml.safe_load(original)
                if not isinstance(config, dict) or not isinstance(config.get("services"), dict):
                    raise ReleaseError("Некорректный release-манифест.")
                for name in ("backend", "frontend"):
                    if not isinstance(config["services"].get(name), dict):
                        raise ReleaseError("Нет секции образа " + name)
                    config["services"][name]["image"] = payload["images"][name]
                # Прочие ключи, в том числе mount Caddy, остаются в манифесте.
                replacement = yaml.safe_dump(config, allow_unicode=True, sort_keys=False)
                snapshot = records / (payload["run"] + ".previous-release.yaml")
                with snapshot.open("x") as destination:
                    os.chmod(snapshot, 0o600)
                    destination.write(original)
                record["previous_compose"] = str(snapshot)
                persist("pull")
                if payload.get("registry_password"):
                    checked(["docker", "login", payload["registry_host"], "--username", payload["registry_user"],
                             "--password-stdin"], data=payload["registry_password"] + "\n", timeout=60)
                for image in payload["images"].values():
                    checked(["docker", "pull", image], timeout=300)
                persist("backup")
                backup_output = checked(["python3", "scripts/backup_database.py", "--env-file", ".env.production",
                                         "--project", "smartbite", "--compose-file", "compose.production.yaml",
                                         "--compose-file", "deploy/compose.egress.yaml", "--compose-file", "deploy/compose.release.yaml"], timeout=300)
                backup_match = re.search(r"(/opt/smartbite/deploy/backups/smartbite-[A-Za-z0-9-]+\.dump)\s*$", backup_output)
                if not backup_match:
                    raise ReleaseError("Не подтверждено имя проверенной копии БД.")
                backup = Path(backup_match.group(1))
                metadata = json.loads(backup.with_suffix(".json").read_text())
                if metadata.get("restore_verified") is not True:
                    raise ReleaseError("Копия не прошла полное восстановление.")
                record["backup"] = str(backup)
                # Если оператор параллельно менял манифест/приложение, не затираем его выпуск.
                if release_path.read_text() != original:
                    raise ReleaseError("Release-манифест изменился другим процессом; выпуск остановлен.")
                for name, old in running.items():
                    if checked(compose + ["ps", "-q", name]) != old["container"]:
                        raise ReleaseError("Рабочие сервисы изменились другим выпуском; остановка.")
                if config_identities(root, required) != initial_identities:
                    raise ReleaseError("Конфигурация или backup-скрипт изменились параллельно; выпуск остановлен.")
                persist("applying")
                atomic_write(release_path, replacement)
                checked(compose + ["up", "-d", "--no-build", "--no-deps", "--wait", "--wait-timeout", "90",
                                   "backend", "frontend"], timeout=150)
                persist("verifying")
                checked(compose + ["exec", "-T", "backend", "python", "-m", "alembic", "check"], timeout=60)
                for name, image in payload["images"].items():
                    expected = checked(["docker", "image", "inspect", "--format", "{{.Id}}", image])
                    container = checked(compose + ["ps", "-q", name])
                    actual = checked(["docker", "inspect", "--format", "{{.Image}}", container])
                    if expected != actual:
                        raise ReleaseError("Запущен другой образ: " + name)
                for name in ("db", "proxy", "gemini-egress"):
                    if checked(compose + ["ps", "-q", name]) != running[name]["container"]:
                        raise ReleaseError("Неожиданно изменился инфраструктурный сервис: " + name)
                # Только health HTTP, без генерации, регистрации, SMTP и браузера.
                checked(["python3", "-c", "import urllib.request; r=urllib.request.urlopen('https://mysmartbite.ru/api/health',timeout=15); assert r.status==200"], timeout=25)
                persist("completed")
                print("Выпуск завершён: " + payload["revision"] + "; journal: " + str(record_path))
            except Exception:
                # Не откатываем схему или приложение автоматически: совместимость проверяет оператор.
                record["attention_required"] = True
                atomic_write(record_path, json.dumps(record, indent=2) + "\n")
                atomic_write(active_path, json.dumps(record, indent=2) + "\n")
                raise


if __name__ == "__main__":
    try:
        release(globals()["PAYLOAD"])
    except Exception:
        # Никаких сырых исключений Docker/YAML, env или тела запроса в CI-журнале.
        print("Выпуск не подтверждён. Проверьте stage в /opt/smartbite/deploy/ci-runs; не повторяйте до inspect.")
        raise SystemExit(1)
