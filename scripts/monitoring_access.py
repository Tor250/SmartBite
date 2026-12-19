#!/usr/bin/env python3
"""Печатает SSH-туннель к Grafana по проверенным metadata локального Docker."""

import argparse
import ipaddress
import json
import re
import shlex
import subprocess
import sys
import time

NETWORK = "smartbite_monitoring"
IMAGE_DIGEST = "sha256:0dcf4655bb133fe9f477dadc16c89b28d3da234b4598221ea693c391ac0d68b2"
AMD64_DIGEST = "sha256:39ea0b320e028714b493a24fe8b3fc6223bbced72c3af22016fa485e74c0d2f5"
IMAGE_REFERENCE = "grafana/grafana:13.4.0@" + IMAGE_DIGEST
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]
TOTAL_TIMEOUT = 10.0
COMMAND_TIMEOUT = 5.0
MAX_OUTPUT = 131072
ERROR_MESSAGE = "Не удалось безопасно определить доступ к Grafana. Проверьте запуск и конфигурацию мониторинга."
CONTAINER_TEMPLATE = (
    '{"id":{{json .Id}},"running":{{json .State.Running}},'
    '"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}},'
    '"started":{{json .State.StartedAt}},"image_ref":{{json .Config.Image}},'
    '"image_id":{{json .Image}},"user":{{json .Config.User}},'
    '"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
    '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
    '"readonly":{{json .HostConfig.ReadonlyRootfs}},'
    '"privileged":{{json .HostConfig.Privileged}},'
    '"cap_drop":{{json .HostConfig.CapDrop}},"cap_add":{{json .HostConfig.CapAdd}},'
    '"security_opt":{{json .HostConfig.SecurityOpt}},'
    '"network_mode":{{json .HostConfig.NetworkMode}},"pid_mode":{{json .HostConfig.PidMode}},'
    '"memory":{{json .HostConfig.Memory}},"nano_cpus":{{json .HostConfig.NanoCpus}},'
    '"pids_limit":{{json .HostConfig.PidsLimit}},'
    '"port_bindings":{{json .HostConfig.PortBindings}},'
    '"ports":{{json .NetworkSettings.Ports}},"networks":{{json .NetworkSettings.Networks}}}'
)
NETWORK_TEMPLATE = (
    '{"id":{{json .Id}},"name":{{json .Name}},"internal":{{json .Internal}},'
    '"driver":{{json .Driver}},"scope":{{json .Scope}},'
    '"ipam":{{json .IPAM.Config}}}'
)


class AccessError(Exception):
    """Закрытый отказ: metadata/вывод Docker не попадают в сообщение ошибки."""


def _alias(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", value):
        raise AccessError
    return value


def _run(arguments, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise AccessError
    try:
        result = subprocess.run(
            DOCKER + arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="strict",
            timeout=min(COMMAND_TIMEOUT, remaining),
            check=False,
            shell=False,
        )
        if result.returncode != 0 or len(result.stdout) > MAX_OUTPUT:
            raise AccessError
        if time.monotonic() >= deadline:
            raise AccessError
        return result.stdout.strip()
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        raise AccessError from None


def _object(arguments, deadline):
    try:
        value = json.loads(_run(arguments, deadline))
    except (ValueError, TypeError):
        raise AccessError from None
    if not isinstance(value, dict):
        raise AccessError
    return value


def _container(container_id, deadline):
    item = _object(["container", "inspect", container_id, "--format", CONTAINER_TEMPLATE], deadline)
    if (
        item.get("id") != container_id
        or item.get("running") is not True
        or item.get("health") != "healthy"
        or not isinstance(item.get("started"), str)
        or not item["started"]
        or item.get("project") != "smartbite"
        or item.get("service") != "grafana"
        or item.get("image_ref") != IMAGE_REFERENCE
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(item.get("image_id", "")))
        or item.get("user") != "472:0"
        or item.get("readonly") is not True
        or item.get("privileged") is not False
        or item.get("cap_drop") != ["ALL"]
        or item.get("cap_add") not in (None, [])
        or item.get("security_opt") != ["no-new-privileges:true"]
        or item.get("network_mode") != NETWORK
        or item.get("pid_mode") not in ("", None)
        or item.get("memory") != 256 * 1024 * 1024
        or item.get("nano_cpus") != 500000000
        or item.get("pids_limit") != 128
        or item.get("port_bindings") not in (None, {})
    ):
        raise AccessError
    ports = item.get("ports")
    networks = item.get("networks")
    if ports is not None and (
        not isinstance(ports, dict) or any(value not in (None, []) for value in ports.values())
    ):
        raise AccessError
    if not isinstance(networks, dict) or set(networks) != {NETWORK}:
        raise AccessError
    endpoint = networks[NETWORK]
    if not isinstance(endpoint, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(endpoint.get("NetworkID", ""))):
        raise AccessError
    return item


def _private_ipv4(endpoint, network):
    try:
        address = ipaddress.IPv4Address(endpoint["IPAddress"])
        private_ranges = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        if not any(address in ipaddress.IPv4Network(value) for value in private_ranges):
            raise AccessError
        configs = network["ipam"]
        if not isinstance(configs, list):
            raise AccessError
        for config in configs:
            if not isinstance(config, dict):
                raise AccessError
            subnet = ipaddress.ip_network(config.get("Subnet", ""), strict=True)
            if subnet.version == 4 and address in subnet:
                if address in (subnet.network_address, subnet.broadcast_address):
                    raise AccessError
                if endpoint.get("IPPrefixLen") != subnet.prefixlen:
                    raise AccessError
                return str(address)
    except (KeyError, ValueError, TypeError):
        raise AccessError from None
    raise AccessError


def ssh_command(ssh_host="smartbite-vps"):
    """Только ls/inspect: без Config.Env, exec, Compose, запуска SSH или записи."""
    ssh_host = _alias(ssh_host)
    deadline = time.monotonic() + TOTAL_TIMEOUT
    ids = _run([
        "container", "ls", "--no-trunc",
        "--filter", "label=com.docker.compose.project=smartbite",
        "--filter", "label=com.docker.compose.service=grafana",
        "--format", "{{.ID}}",
    ], deadline).splitlines()
    if len(ids) != 1 or not re.fullmatch(r"[0-9a-f]{64}", ids[0]):
        raise AccessError
    container_id = ids[0]
    item = _container(container_id, deadline)
    endpoint = item["networks"][NETWORK]
    network = _object(["network", "inspect", NETWORK, "--format", NETWORK_TEMPLATE], deadline)
    if (
        network.get("id") != endpoint["NetworkID"]
        or network.get("name") != NETWORK
        or network.get("internal") is not True
        or network.get("driver") != "bridge"
        or network.get("scope") != "local"
    ):
        raise AccessError
    address = _private_ipv4(endpoint, network)
    try:
        digests = json.loads(_run(["image", "inspect", item["image_id"], "--format", "{{json .RepoDigests}}"], deadline))
    except (ValueError, TypeError):
        raise AccessError from None
    if not isinstance(digests, list) or not all(isinstance(value, str) for value in digests):
        raise AccessError
    if not set(digests) & {"grafana/grafana@" + IMAGE_DIGEST, "grafana/grafana@" + AMD64_DIGEST}:
        raise AccessError
    # Не печатаем адрес при рестарте/пересоздании/смене сети во время чтения.
    if _container(container_id, deadline) != item:
        raise AccessError
    return shlex.join([
        "ssh", "-N", "-o", "ExitOnForwardFailure=yes",
        "-L", "127.0.0.1:13000:" + address + ":3000", ssh_host,
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description="Показать SSH-команду к private Grafana; запускать на VPS.")
    parser.add_argument("--ssh-host", default="smartbite-vps", help="Уже настроенный SSH-алиас на ноутбуке.")
    args = parser.parse_args(argv)
    try:
        command = ssh_command(args.ssh_host)
    except KeyboardInterrupt:
        print("Проверка доступа остановлена.", file=sys.stderr)
        return 130
    except Exception:
        print(ERROR_MESSAGE, file=sys.stderr)
        return 1
    print(command)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
