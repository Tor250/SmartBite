"""Создаёт копию PostgreSQL и восстанавливает её в отдельный временный контейнер."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


class BackupError(RuntimeError):
    pass


def run(command, **kwargs):
    """Вывод PostgreSQL может содержать данные, поэтому ошибки возвращаются без него."""
    try:
        return subprocess.run(command, cwd=ROOT, stderr=subprocess.PIPE, check=False,
                              timeout=kwargs.pop("timeout", 120), **kwargs)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BackupError("Команда резервного копирования недоступна или превысила время ожидания.") from error


def checked(command, **kwargs):
    result = run(command, **kwargs)
    if result.returncode:
        stage = next((name for name in ("pg_dump", "pg_restore", "pg_isready", "psql", "config", "run", "rm") if name in command), "Docker")
        raise BackupError(f"Не удалось выполнить {stage}. Содержимое БД не выводится.")
    return result


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_restore(path, image):
    name = "smartbite-restore-check-" + uuid4().hex
    # Пароль относится только к пустой тестовой БД, без сети и опубликованных портов.
    command = ["docker", "run", "--detach", "--rm", "--pull", "never", "--name", name,
               "--network", "none", "--memory", "512m", "--pids-limit", "128",
               "--label", "smartbite.restore-check=true",
               "--mount", "type=volume,destination=/var/lib/postgresql/data",
               "--env", "POSTGRES_DB=smartbite_restore_test",
               "--env", "POSTGRES_PASSWORD=" + secrets.token_hex(24), image]
    created = False
    try:
        checked(command, stdout=subprocess.PIPE)
        created = True
        for _attempt in range(60):
            ready = run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres",
                         "-d", "smartbite_restore_test"], stdout=subprocess.PIPE, timeout=5)
            if ready.returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise BackupError("Тестовая PostgreSQL не стала доступна; архив сохранён.")
        with path.open("rb") as archive:
            checked(["docker", "exec", "-i", name, "pg_restore", "-U", "postgres",
                     "-d", "smartbite_restore_test", "--no-owner", "--no-privileges",
                     "--exit-on-error"], stdin=archive, stdout=subprocess.PIPE)
        # Проверяем чтение ключевых таблиц после полного восстановления схемы и данных.
        result = checked(["docker", "exec", name, "psql", "-X", "-U", "postgres",
                          "-d", "smartbite_restore_test", "-At", "-v", "ON_ERROR_STOP=1", "-c",
                          "SELECT json_build_object('users', (SELECT count(*) FROM users), "
                          "'recipes', (SELECT count(*) FROM recipes), "
                          "'revision', (SELECT version_num FROM alembic_version));"], stdout=subprocess.PIPE)
        try:
            value = json.loads(result.stdout)
            if not isinstance(value, dict) or set(value) != {"users", "recipes", "revision"}:
                raise ValueError()
            if any(type(value[key]) is not int or value[key] < 0 for key in ("users", "recipes")):
                raise ValueError()
            if not isinstance(value["revision"], str) or not value["revision"]:
                raise ValueError()
        except (ValueError, TypeError) as error:
            raise BackupError("Не удалось проверить восстановленную схему; архив сохранён.") from error
        return value
    finally:
        if created:
            # Удаляется только созданный этой проверкой контейнер с уникальным именем.
            checked(["docker", "rm", "--force", "--volumes", name], stdout=subprocess.PIPE)


def create_backup(compose, output_dir):
    config = checked(compose + ["config", "--format", "json"], stdout=subprocess.PIPE)
    try:
        image = json.loads(config.stdout)["services"]["db"]["image"]
        if not isinstance(image, str) or not image:
            raise ValueError()
    except (ValueError, TypeError, KeyError) as error:
        raise BackupError("В Compose не найден образ PostgreSQL сервиса db.") from error
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"smartbite-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"
    final = output_dir / (name + ".dump")
    partial = output_dir / (name + ".partial")
    created_partial = False
    try:
        descriptor = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        created_partial = True
        with os.fdopen(descriptor, "wb") as archive:
            checked(compose + ["exec", "-T", "db", "pg_dump", "-U", "smartbite", "-d", "smartbite", "-Fc"], stdout=archive)
            archive.flush()
            os.fsync(archive.fileno())
        with partial.open("rb") as archive:
            checked(compose + ["exec", "-T", "db", "pg_restore", "--list"], stdin=archive, stdout=subprocess.PIPE)
        # Конечное имя создаётся атомарно, без перезаписи существующего файла.
        os.link(partial, final)
    finally:
        if created_partial and partial.exists():
            partial.unlink()
    metadata = {"sha256": checksum(final), "bytes": final.stat().st_size, "image": image, "restore_verified": False}
    try:
        metadata["restored"] = verify_restore(final, image)
        metadata["restore_verified"] = True
    finally:
        metadata_path = final.with_suffix(".json")
        descriptor = os.open(metadata_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as destination:
            json.dump(metadata, destination, ensure_ascii=False, indent=2)
            destination.write("\n")
    return final


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.production")
    parser.add_argument("--compose-file", action="append", default=None)
    parser.add_argument("--project")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "deploy/backups")
    args = parser.parse_args(argv)
    compose = ["docker", "compose", "--env-file", str(Path(args.env_file).resolve())]
    if args.project:
        compose += ["--project-name", args.project]
    for path in args.compose_file or ["compose.production.yaml"]:
        compose += ["-f", str(Path(path).resolve())]
    try:
        final = create_backup(compose, args.output_dir.resolve())
    except BackupError as error:
        print(str(error))
        print("Резервная копия не подтверждена; завершённый архив, если создан, оставлен в каталоге копий.")
        return 1
    except OSError:
        print("Резервная копия не подтверждена. Проверьте Docker, свободное место и файлы в каталоге копий.")
        return 1
    print(f"Архив создан, контрольная сумма записана, восстановление проверено: {final}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
