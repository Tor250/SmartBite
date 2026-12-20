"""Собирает два образа, проверяет их на синтетическом стенде и явно публикует."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
REVISION = re.compile(r"[0-9a-f]{40}\Z")
REGISTRY = re.compile(r"(?:ghcr\.io|registry\.gitlab\.com)/[a-z0-9][a-z0-9._/-]*\Z")


def push_failure_code(stdout, stderr):
    """Возвращает только закрытый код; исходный вывод реестра не раскрывается."""
    output = ((stdout or "")[-32768:] + "\n" + (stderr or "")[-32768:]).casefold()
    if output.strip() == "eof":
        return "registry_connection_failed"
    groups = (
        ("registry_quota_exceeded", ("quota exceeded", "storage limit", "billing limit")),
        ("registry_rate_limited", ("toomanyrequests", "too many requests", "rate limit")),
        ("registry_unavailable", ("500 internal server error", "502 bad gateway", "503 service unavailable",
                                   "504 gateway timeout", "http status: 500", "http status: 502",
                                   "http status: 503", "http status: 504")),
        ("registry_authentication_failed", ("unauthorized", "authentication required", "invalid token")),
        ("registry_permission_denied", ("permission_denied", "permission denied", "write_package",
                                        "requested access to the resource is denied", "403 forbidden",
                                        "insufficient_scope", "installation not allowed")),
        ("registry_manifest_rejected", ("manifest invalid", "manifest_invalid", "blob unknown", "blob_unknown")),
        ("registry_connection_failed", ("i/o timeout", "connection reset", "connection refused",
                                        "tls handshake timeout", "no such host", "network is unreachable",
                                        "unexpected eof", ": eof", "\neof")),
    )
    for code, patterns in groups:
        if any(pattern in output for pattern in patterns):
            return code
    return "registry_push_failed"


def checked(args, *, env=None, data=None, timeout=600):
    """Не печатает вывод Docker, где могут оказаться реквизиты реестра."""
    publishing = list(args[:2]) == ["docker", "push"]
    try:
        value = subprocess.run(args, cwd=ROOT, env=env, input=data, capture_output=True,
                               text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        if publishing:
            code = "registry_timeout" if isinstance(error, subprocess.TimeoutExpired) else "registry_command_unavailable"
            raise RuntimeError("Публикация не подтверждена. Закрытая причина: " + code + ".") from None
        raise RuntimeError("Команда недоступна или превышен лимит времени; проверьте состояние запуска.") from error
    if value.returncode:
        if publishing:
            code = push_failure_code(value.stdout, value.stderr)
            raise RuntimeError("Не пройдена публикация образа. Закрытая причина: " + code
                               + ". Код: " + str(value.returncode))
        raise RuntimeError("Не пройдена стадия: " + " ".join(args[:3]) + ". Код: " + str(value.returncode))
    return value.stdout.strip()


def verify_smoke_mounts(config):
    """DinD не видит файлов job-контейнера: все host bind mounts запрещены."""
    if not isinstance(config, dict) or not isinstance(config.get("services"), dict):
        raise RuntimeError("Не подтверждена структура синтетического Compose.")
    for service in config["services"].values():
        for mount in service.get("volumes", []):
            if not isinstance(mount, dict) or mount.get("type") == "bind":
                raise RuntimeError("Синтетический стенд не должен зависеть от host bind mounts.")


def build_and_check(revision, registry, *, publish=False, output=Path("ci-artifacts/images.json"), smoke_host="127.0.0.1"):
    if not REVISION.fullmatch(revision) or not REGISTRY.fullmatch(registry) or ".." in registry:
        raise ValueError("Нужны полный SHA коммита и адрес ghcr.io или registry.gitlab.com без тега.")
    if smoke_host not in ("127.0.0.1", "docker"):
        raise ValueError("Проверки разрешены только на runner localhost или изолированном Docker-in-Docker.")
    if smoke_host == "docker" and os.environ.get("DOCKER_HOST") != "tcp://docker:2376":
        raise ValueError("Для Docker-in-Docker нужен отдельный TLS daemon docker:2376.")
    if smoke_host == "127.0.0.1" and os.environ.get("DOCKER_HOST", "") not in ("", "unix:///var/run/docker.sock"):
        raise ValueError("Обычная smoke-проверка не допускает внешний Docker daemon.")
    if checked(["git", "rev-parse", "HEAD"]) != revision:
        raise ValueError("SHA исходников не совпадает с SHA выпуска.")
    if checked(["git", "status", "--porcelain", "--untracked-files=normal"]):
        raise ValueError("Есть изменённые или неотслеживаемые файлы: нужен чистый checkout коммита.")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise ValueError("Манифест уже существует: не перезаписывайте свидетельство прежнего запуска.")
    images = {name: registry + "/" + name + ":" + revision for name in ("backend", "frontend")}
    with tempfile.TemporaryDirectory(prefix="smartbite-ci-images-") as temporary:
        temp = Path(temporary)
        # Compose получает только синтетические настройки, не окружение рабочего сайта.
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": temporary,
               "DOCKER_CONFIG": str(temp / "docker"), "PUBLIC_ORIGIN": "https://smartbite.example.test",
               "ACME_EMAIL": "owner@example.test", "POSTGRES_PASSWORD": "ab" * 32,
               "SMARTBITE_EMAIL_CODE_SECRET": "synthetic-independent-ci-email-secret",
               "SMARTBITE_IMAGE_TAG": revision, "NEXT_PUBLIC_API_URL": ""}
        # GitLab Docker-in-Docker - отдельный TLS daemon; реквизиты registry сюда не копируются.
        for name in ("DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
            if os.environ.get(name):
                env[name] = os.environ[name]
        env_file = temp / "synthetic.env"
        env_file.touch(mode=0o600)
        env_file.write_text("".join(name + "=" + env[name] + "\n" for name in (
            "PUBLIC_ORIGIN", "ACME_EMAIL", "POSTGRES_PASSWORD", "SMARTBITE_EMAIL_CODE_SECRET", "SMARTBITE_IMAGE_TAG")))
        project = "smartbite-ci-" + temp.name.rsplit("-", 1)[-1]
        proxy_image = project + "-proxy:smoke"
        override = temp / "images.yaml"
        body = "services:\n" + "".join(
            "  " + name + ":\n    image: " + image + "\n" for name, image in images.items())
        # Host запроса должен совпадать с адресом сайта в синтетическом Caddy.
        body += ("  proxy:\n    image: " + proxy_image + "\n    volumes: !reset []\n"
                 "    environment:\n      PUBLIC_ORIGIN: http://" + smoke_host + "\n")
        if smoke_host == "docker":
            # Порт принадлежит временному dind service, не production VPS.
            body += "    ports: !override\n      - '0.0.0.0:18080:80'\n"
        override.write_text(body)
        checked(["python3", "scripts/check_vps_config.py", "--env-file", str(env_file), "--allow-demo"],
                env=env, timeout=60)
        for name, image in images.items():
            args = ["docker", "build", "--label", "org.opencontainers.image.revision=" + revision,
                    "--tag", image]
            if name == "frontend":
                args += ["--build-arg", "NEXT_PUBLIC_API_URL="]
            print("Сборка: " + name, flush=True)
            checked(args + [name], env=env)
        # Передаём daemon только публичный Caddyfile, а не bind-путь checkout job.
        caddyfile = ROOT / "deploy/Caddyfile"
        if caddyfile.is_symlink() or not caddyfile.is_file():
            raise ValueError("Не подтверждён обычный публичный deploy/Caddyfile.")
        proxy_context = temp / "proxy-build"
        (proxy_context / "deploy").mkdir(parents=True)
        (proxy_context / "deploy/Caddyfile").write_bytes(caddyfile.read_bytes())
        checked(["docker", "build", "--file", "-", "--tag", proxy_image, str(proxy_context)], env=env,
                data="FROM caddy:2-alpine\nCOPY deploy/Caddyfile /etc/caddy/Caddyfile\n")
        # Имена проекта/томов уникальны. Никаких production volume, сети Xray или внешних ключей.
        compose = ["docker", "compose", "--env-file", str(env_file), "-p", project,
                   "-f", "compose.production.yaml", "-f", "deploy/compose.check.yaml", "-f", str(override)]
        started = False
        try:
            config = json.loads(checked(compose + ["config", "--format", "json"], env=env, timeout=60))
            verify_smoke_mounts(config)
            started = True
            checked(compose + ["up", "--no-build", "-d", "--wait", "--wait-timeout", "180"], env=env, timeout=240)
            checked(compose + ["exec", "-T", "backend", "python", "-m", "alembic", "check"], env=env, timeout=60)
            smoke_url = "http://" + smoke_host + ":18080"
            checked(["python3", "scripts/check_running_stack.py", "--api-url", smoke_url,
                     "--web-url", smoke_url], env=env, timeout=120)
            # Подтверждаем, что стенд запускал именно собранные, а не случайные прежние образы.
            image_ids = {}
            for name, image in images.items():
                expected = checked(["docker", "image", "inspect", "--format", "{{.Id}}", image], env=env)
                container = checked(compose + ["ps", "-q", name], env=env)
                actual = checked(["docker", "inspect", "--format", "{{.Image}}", container], env=env)
                if actual != expected:
                    raise RuntimeError("Стенд использовал другой образ: " + name)
                image_ids[name] = expected
            checked(["python3", "scripts/backup_database.py", "--env-file", str(env_file), "--project", project,
                     "--compose-file", "compose.production.yaml", "--compose-file", "deploy/compose.check.yaml",
                     "--compose-file", str(override), "--output-dir", str(temp / "backups")], env=env, timeout=180)
        finally:
            try:
                if started:
                    # Удаляем только уникальный синтетический проект этого запуска.
                    checked(compose + ["down", "--volumes", "--remove-orphans"], env=env, timeout=120)
            finally:
                # Helper никогда не публикуется и не используется в production.
                checked(["docker", "image", "rm", proxy_image], env=env, timeout=60)
        result = {"revision": revision, "smoke_verified": True, "published": False,
                  "local_image_ids": image_ids, "images": images}
        if publish:
            user = os.environ.get("CI_REGISTRY_USER", "")
            password = os.environ.get("CI_REGISTRY_PASSWORD", "")
            if not user or not password:
                raise ValueError("Для публикации нужны CI_REGISTRY_USER и CI_REGISTRY_PASSWORD из секретов CI.")
            checked(["docker", "login", registry.split("/")[0], "--username", user, "--password-stdin"],
                    env=env, data=password + "\n", timeout=60)
            immutable = {}
            for name, image in images.items():
                print("Публикация: " + name, flush=True)
                checked(["docker", "push", image], env=env, timeout=300)
                entries = json.loads(checked(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", image], env=env))
                prefix = registry + "/" + name + "@sha256:"
                matches = [entry for entry in entries if entry.startswith(prefix)
                           and re.fullmatch(r"[0-9a-f]{64}", entry[len(prefix):])]
                if len(matches) != 1:
                    raise RuntimeError("Не удалось подтвердить digest опубликованного образа: " + name)
                immutable[name] = matches[0]
            result.update(published=True, images=immutable)
        # Манифест содержит только SHA и публичные имена образов, без токенов/данных БД.
        with output.open("x") as destination:
            json.dump(result, destination, indent=2)
            destination.write("\n")
        print("Проверки образов завершены; манифест: " + str(output), flush=True)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--registry", required=True)
    parser.add_argument("--publish", action="store_true", help="Явно опубликовать проверенные образы")
    parser.add_argument("--smoke-host", choices=("127.0.0.1", "docker"), default="127.0.0.1")
    parser.add_argument("--output", type=Path, default=Path("ci-artifacts/images.json"))
    args = parser.parse_args(argv)
    try:
        build_and_check(args.revision, args.registry, publish=args.publish, output=args.output, smoke_host=args.smoke_host)
    except (ValueError, RuntimeError) as error:
        print(str(error))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
