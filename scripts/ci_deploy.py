"""Передаёт подтверждённый выпуск по SSH; секреты только из env, без журналирования."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def deploy(manifest, confirmation):
    from ci_release import validate

    value = json.loads(manifest.read_text())
    if value.get("published") is not True or value.get("smoke_verified") is not True:
        raise ValueError("Нужен опубликованный манифест после проверки тех же образов.")
    revision = os.environ.get("CI_COMMIT_SHA", "")
    if value.get("revision") != revision:
        raise ValueError("SHA манифеста не совпадает с коммитом текущего CI.")
    if os.environ.get("CI_DEFAULT_BRANCH_ALLOWED") != "true":
        raise ValueError("Production допускается только с основной ветки и отдельным разрешением окружения.")
    host = os.environ.get("SMARTBITE_DEPLOY_HOST", "")
    user = os.environ.get("SMARTBITE_DEPLOY_USER", "smartbite")
    if host != "212.8.229.47" or user != "smartbite":
        raise ValueError("Подтвердите целевой VPS SmartBite и отдельного пользователя.")
    key = os.environ.get("SMARTBITE_DEPLOY_SSH_KEY", "")
    known_hosts = os.environ.get("SMARTBITE_DEPLOY_KNOWN_HOSTS", "")
    if not key or not known_hosts:
        raise ValueError("Нужны отдельный SSH-ключ и заранее проверенный known_hosts в секретах окружения.")
    registry_host = next(iter(value["images"].values())).split("/")[0]
    payload = {"root": "/opt/smartbite", "confirmation": confirmation, "revision": revision,
               "images": value["images"], "run": os.environ.get("CI_RELEASE_RUN", ""),
               "registry_host": registry_host, "registry_user": os.environ.get("CI_REGISTRY_USER", ""),
               "registry_password": os.environ.get("CI_REGISTRY_PASSWORD", "")}
    validate(payload)
    payload["script"] = (ROOT / "scripts/ci_release.py").read_text()
    with tempfile.TemporaryDirectory(prefix="smartbite-ci-ssh-") as temporary:
        folder = Path(temporary)
        for name, content in (("key", key), ("known_hosts", known_hosts)):
            target = folder / name
            with target.open("x") as destination:
                os.chmod(target, 0o600)
                destination.write(content.rstrip() + "\n")
        # Код и реквизиты идут в stdin SSH, не в аргументах процесса и не в файлах отчёта.
        bootstrap = "import json,sys;p=json.load(sys.stdin);exec(compile(p.pop('script'),'<ci-release>','exec'),{'__name__':'__main__','PAYLOAD':p})"
        remote = "python3 -c " + "'" + bootstrap.replace("'", "'\"'\"'") + "'"
        args = ["ssh", "-F", "/dev/null", "-i", str(folder / "key"), "-o", "IdentitiesOnly=yes",
                "-o", "UserKnownHostsFile=" + str(folder / "known_hosts"), "-o", "StrictHostKeyChecking=yes",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=20",
                "-o", "ServerAliveCountMax=3", user + "@" + host, remote]
        try:
            result = subprocess.run(args, input=json.dumps(payload), text=True, capture_output=True, timeout=1000)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("SSH прерван: исход неизвестен. Проверьте journal по CI_RELEASE_RUN до повторной попытки.") from error
        if result.returncode:
            raise RuntimeError("Удалённый выпуск не подтверждён. Сначала проверьте его journal и сервисы; автоматического повтора нет.")
        print("Удалённый выпуск подтверждён для коммита " + revision)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("ci-artifacts/images.json"))
    parser.add_argument("--confirm", required=True, help="Только явное DEPLOY после разрешения оператора")
    args = parser.parse_args(argv)
    try:
        deploy(args.manifest, args.confirm)
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        # Тексты ошибок здесь постоянные, без исходных секретов и удалённого stderr.
        if isinstance(error, (ValueError, RuntimeError)):
            print(str(error))
        else:
            print("Неполная конфигурация выпуска; проверьте манифест и секреты окружения.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
