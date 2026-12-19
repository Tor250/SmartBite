"""Синтетические проверки доступа: Docker, SSH и реальные metadata не вызываются."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("monitoring_access_under_test", ROOT / "scripts/monitoring_access.py")
access = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(access)
CONTAINER_ID = "a" * 64
NETWORK_ID = "b" * 64
IMAGE_ID = "sha256:" + "c" * 64


def valid_container():
    return {
        "id": CONTAINER_ID, "running": True, "health": "healthy",
        "started": "2026-12-19T03:00:00Z",
        "image_ref": access.IMAGE_REFERENCE, "image_id": IMAGE_ID,
        "user": "472:0", "project": "smartbite", "service": "grafana",
        "readonly": True, "privileged": False, "cap_drop": ["ALL"],
        "cap_add": None, "security_opt": ["no-new-privileges:true"],
        "network_mode": access.NETWORK, "pid_mode": "",
        "memory": 256 * 1024 * 1024, "nano_cpus": 500000000, "pids_limit": 128,
        "port_bindings": {}, "ports": {"3000/tcp": None},
        "networks": {access.NETWORK: {
            "NetworkID": NETWORK_ID, "IPAddress": "172.20.0.4", "IPPrefixLen": 16,
        }},
    }


def valid_network():
    return {
        "id": NETWORK_ID, "name": access.NETWORK, "internal": True,
        "driver": "bridge", "scope": "local", "ipam": [{"Subnet": "172.20.0.0/16"}],
    }


def mock_docker(monkeypatch, *, container=None, network=None, ids=None, digests=None, final=None):
    item = valid_container() if container is None else container
    net = valid_network() if network is None else network
    listed = CONTAINER_ID if ids is None else ids
    images = ["grafana/grafana@" + access.IMAGE_DIGEST] if digests is None else digests
    calls = []
    inspections = 0

    def fake_run(command, **kwargs):
        nonlocal inspections
        calls.append((command, kwargs))
        assert command[:3] == ["docker", "--host", "unix:///var/run/docker.sock"]
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["stderr"] is subprocess.DEVNULL
        assert kwargs["stdout"] is subprocess.PIPE
        assert kwargs["shell"] is False
        assert 0 < kwargs["timeout"] <= 5
        assert "env" not in kwargs
        args = command[3:]
        if args[:2] == ["container", "ls"]:
            assert args == [
                "container", "ls", "--no-trunc",
                "--filter", "label=com.docker.compose.project=smartbite",
                "--filter", "label=com.docker.compose.service=grafana", "--format", "{{.ID}}",
            ]
            output = listed
        elif args[:2] == ["container", "inspect"]:
            assert args == ["container", "inspect", CONTAINER_ID, "--format", access.CONTAINER_TEMPLATE]
            inspections += 1
            output = json.dumps(final if inspections > 1 and final is not None else item)
        elif args[:2] == ["network", "inspect"]:
            assert args == ["network", "inspect", access.NETWORK, "--format", access.NETWORK_TEMPLATE]
            output = json.dumps(net)
        elif args[:2] == ["image", "inspect"]:
            assert args == ["image", "inspect", IMAGE_ID, "--format", "{{json .RepoDigests}}"]
            output = json.dumps(images)
        else:
            pytest.fail("Неразрешённая Docker-подкоманда")
        return SimpleNamespace(returncode=0, stdout=output)

    monkeypatch.setattr(access.subprocess, "run", fake_run)
    return calls


def test_prints_only_safe_mac_tunnel_without_launching_it(monkeypatch, capsys):
    calls = mock_docker(monkeypatch)
    assert access.main([]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == (
        "ssh -N -o ExitOnForwardFailure=yes "
        "-L 127.0.0.1:13000:172.20.0.4:3000 smartbite-vps\n"
    )
    assert len(calls) == 5
    for command, _ in calls:
        assert not any(word in command for word in ("exec", "up", "run", "compose", "pull", "start", "ssh"))
    assert ".Config.Env" not in access.CONTAINER_TEMPLATE
    assert "{{json .}}" not in access.CONTAINER_TEMPLATE
    assert ".Config.Labels}}" not in access.CONTAINER_TEMPLATE


def test_command_uses_current_ip_and_configured_safe_alias(monkeypatch):
    item = valid_container()
    item["networks"][access.NETWORK]["IPAddress"] = "172.20.0.99"
    mock_docker(monkeypatch, container=item)
    command = access.ssh_command("my-vps.example")
    assert "127.0.0.1:13000:172.20.0.99:3000" in command
    assert command.endswith(" my-vps.example")


def test_platform_digest_is_accepted_only_with_exact_pinned_reference(monkeypatch):
    mock_docker(monkeypatch, digests=["grafana/grafana@" + access.AMD64_DIGEST])
    assert access.ssh_command().startswith("ssh -N ")


def test_cli_image_pin_matches_checked_in_lock():
    lock = json.loads((ROOT / "deploy/monitoring/images.lock.json").read_text())["images"]["grafana"]
    assert access.IMAGE_REFERENCE == lock["reference"]
    assert access.IMAGE_DIGEST == lock["index_digest"]
    assert access.AMD64_DIGEST == lock["linux_amd64_digest"]


@pytest.mark.parametrize("ids", ["", CONTAINER_ID + "\n" + "d" * 64, "abc123", "-option", CONTAINER_ID + ";echo"])
def test_missing_multiple_or_malformed_container_is_closed(monkeypatch, ids):
    calls = mock_docker(monkeypatch, ids=ids)
    with pytest.raises(access.AccessError):
        access.ssh_command()
    assert len(calls) == 1


@pytest.mark.parametrize("alias", ["-oProxyCommand=bad", "user@host", "host;echo", "host\nx", "x/y", "", "a" * 64])
def test_unsafe_ssh_alias_rejected_before_any_docker_call(monkeypatch, alias):
    calls = mock_docker(monkeypatch)
    with pytest.raises(access.AccessError):
        access.ssh_command(alias)
    assert calls == []


@pytest.mark.parametrize(("field", "value"), [
    ("running", False), ("health", None), ("health", "starting"), ("health", "unhealthy"),
    ("started", ""), ("id", "d" * 64), ("project", "other"), ("service", "backend"),
    ("image_ref", "grafana/grafana:latest"), ("image_id", "not-an-id"),
    ("user", "0:0"), ("readonly", False), ("privileged", True),
    ("cap_drop", []), ("cap_add", ["NET_ADMIN"]), ("security_opt", []),
    ("network_mode", "host"), ("pid_mode", "host"), ("memory", 0),
    ("nano_cpus", 0), ("pids_limit", 0),
    ("port_bindings", {"3000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "13000"}]}),
    ("ports", {"3000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "13000"}]}),
    ("ports", "malformed"), ("networks", {}), ("networks", []),
])
def test_unhealthy_unpinned_or_unsafe_container_rejected(monkeypatch, field, value):
    item = valid_container()
    item[field] = value
    mock_docker(monkeypatch, container=item)
    with pytest.raises(access.AccessError):
        access.ssh_command()


def test_additional_network_is_not_allowed_even_if_internal_monitoring_present(monkeypatch):
    item = valid_container()
    item["networks"]["smartbite_data"] = deepcopy(item["networks"][access.NETWORK])
    mock_docker(monkeypatch, container=item)
    with pytest.raises(access.AccessError):
        access.ssh_command()


@pytest.mark.parametrize(("field", "value"), [
    ("id", "d" * 64), ("name", "other"), ("internal", False),
    ("driver", "host"), ("scope", "swarm"), ("ipam", []),
    ("ipam", [{"Subnet": "192.168.0.0/24"}]), ("ipam", [{"Subnet": "bad"}]),
])
def test_wrong_or_external_network_rejected(monkeypatch, field, value):
    network = valid_network()
    network[field] = value
    mock_docker(monkeypatch, network=network)
    with pytest.raises(access.AccessError):
        access.ssh_command()


@pytest.mark.parametrize("address", [
    "127.0.0.1", "0.0.0.0", "8.8.8.8", "169.254.1.1", "::1",
    "172.20.0.0", "172.20.255.255", "172.21.0.4", "host", "172.20.0.4;echo",
])
def test_only_current_private_in_subnet_ipv4_is_used(monkeypatch, address):
    item = valid_container()
    item["networks"][access.NETWORK]["IPAddress"] = address
    mock_docker(monkeypatch, container=item)
    with pytest.raises(access.AccessError):
        access.ssh_command()


@pytest.mark.parametrize("digests", [[], ["grafana/grafana@sha256:" + "d" * 64], ["foreign@" + access.IMAGE_DIGEST], None, "bad"])
def test_missing_or_untrusted_repository_digest_is_closed(monkeypatch, digests):
    mock_docker(monkeypatch, digests=[] if digests is None else digests)
    with pytest.raises(access.AccessError):
        access.ssh_command()


@pytest.mark.parametrize("field", ["started", "health", "networks"])
def test_mid_read_restart_or_endpoint_change_emits_no_tunnel(monkeypatch, capsys, field):
    final = valid_container()
    if field == "started":
        final[field] = "2026-12-19T04:00:00Z"
    elif field == "health":
        final[field] = "unhealthy"
    else:
        final["networks"][access.NETWORK]["IPAddress"] = "172.20.0.99"
    mock_docker(monkeypatch, final=final)
    assert access.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == access.ERROR_MESSAGE + "\n"


@pytest.mark.parametrize("failure", ["timeout", "missing", "exit", "badjson", "large", "unexpected"])
def test_docker_failures_do_not_leak_raw_output(monkeypatch, capsys, failure):
    def fail(*args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("sensitive-command", 5, output="SECRET", stderr="SECRET")
        if failure == "missing":
            raise FileNotFoundError("SECRET")
        if failure == "unexpected":
            raise RuntimeError("SECRET")
        if failure == "exit":
            return SimpleNamespace(returncode=1, stdout="SECRET")
        if failure == "large":
            return SimpleNamespace(returncode=0, stdout="S" * (access.MAX_OUTPUT + 1))
        if args[0][3:5] == ["container", "ls"]:
            return SimpleNamespace(returncode=0, stdout=CONTAINER_ID)
        return SimpleNamespace(returncode=0, stdout="{SECRET")

    monkeypatch.setattr(access.subprocess, "run", fail)
    assert access.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == access.ERROR_MESSAGE + "\n"
    assert "SECRET" not in captured.err


def test_total_deadline_exhausted_during_metadata_lookup(monkeypatch, capsys):
    clock = [0.0]
    mock_docker(monkeypatch)
    fake_run = access.subprocess.run

    def delayed(command, **kwargs):
        clock[0] += 3
        return fake_run(command, **kwargs)

    monkeypatch.setattr(access.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(access.subprocess, "run", delayed)
    assert access.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == access.ERROR_MESSAGE + "\n"
    assert clock[0] == 12


def test_no_process_is_started_after_deadline(monkeypatch):
    calls = mock_docker(monkeypatch)
    monkeypatch.setattr(access.time, "monotonic", lambda: 10.0)
    with pytest.raises(access.AccessError):
        access._run(["container", "ls"], 10.0)
    assert calls == []


def test_invalid_cli_flag_is_usage_error_without_docker(monkeypatch):
    calls = mock_docker(monkeypatch)
    with pytest.raises(SystemExit) as exc:
        access.main(["--execute"])
    assert exc.value.code == 2
    assert calls == []
