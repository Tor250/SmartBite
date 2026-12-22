"""Изолированные проверки CI/CD: только временные файлы и подменённые команды."""

import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import ci_deploy
import ci_images
import ci_release


SHA = "a" * 40
REGISTRY = "ghcr.io/tor250/smartbite"
IMAGES = {name: REGISTRY + "/" + name + "@sha256:" + "b" * 64 for name in ("backend", "frontend")}


def payload():
    return {"root": "/opt/smartbite", "confirmation": "DEPLOY", "revision": SHA,
            "run": "123-1", "images": copy.deepcopy(IMAGES), "registry_host": "ghcr.io"}


class ReleaseContract(unittest.TestCase):
    def test_valid_digest_pair(self):
        ci_release.validate(payload())

    def test_rejects_unconfirmed_release_before_mutation(self):
        for field, value in (("confirmation", ""), ("root", "/"), ("revision", "main"), ("run", "../123")):
            with self.subTest(field=field):
                candidate = payload()
                candidate[field] = value
                with patch("ci_release.subprocess.run") as run, patch("ci_release.Path.open") as opened:
                    with self.assertRaises(ci_release.ReleaseError):
                        ci_release.release(candidate)
                    run.assert_not_called()
                    opened.assert_not_called()

    def test_rejects_mutable_and_foreign_images(self):
        for image in (REGISTRY + "/backend:latest", REGISTRY + "/backend:" + SHA,
                      "evil.example/project/backend@sha256:" + "b" * 64,
                      "ghcr.io/other/project/backend@sha256:" + "b" * 64):
            with self.subTest(image=image):
                candidate = payload()
                candidate["images"]["backend"] = image
                with self.assertRaises(ci_release.ReleaseError):
                    ci_release.validate(candidate)

    def test_requires_exact_service_pair_and_registry(self):
        for change in ({"images": {"backend": IMAGES["backend"]}}, {"registry_host": "registry.gitlab.com"}):
            candidate = {**payload(), **change}
            with self.assertRaises(ci_release.ReleaseError):
                ci_release.validate(candidate)

    def test_atomic_write_replaces_only_exact_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target, other = folder / "release.yaml", folder / "keep.txt"
            target.write_text("old")
            other.write_text("keep")
            ci_release.atomic_write(target, "new")
            self.assertEqual(target.read_text(), "new")
            self.assertEqual(other.read_text(), "keep")
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["keep.txt", "release.yaml"])
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)


class ImageContract(unittest.TestCase):
    def test_invalid_inputs_never_run_docker(self):
        for sha, registry in (("main", REGISTRY), (SHA, "evil.example/a"), (SHA, REGISTRY + "/../wrong")):
            with patch("ci_images.subprocess.run") as run:
                with self.assertRaises(ValueError):
                    ci_images.build_and_check(sha, registry)
                run.assert_not_called()

    def test_dirty_source_or_wrong_commit_never_builds(self):
        for values in (("b" * 40,), (SHA, " M backend/app/main.py")):
            with patch("ci_images.checked", side_effect=values) as run:
                with self.assertRaises(ValueError):
                    ci_images.build_and_check(SHA, REGISTRY)
                self.assertFalse(any(c.args[0][:2] == ["docker", "build"] for c in run.call_args_list))

    def test_checked_never_prints_docker_error_or_password(self):
        result = subprocess.CompletedProcess([], 1, "credential", "sensitive-data")
        with patch("ci_images.subprocess.run", return_value=result):
            with self.assertRaises(RuntimeError) as error:
                ci_images.checked(["docker", "login", "ghcr.io"], data="secret")
            self.assertNotIn("sensitive", str(error.exception))
            self.assertNotIn("credential", str(error.exception))
            self.assertNotIn("secret", str(error.exception))

    def test_timeout_not_reported_as_success(self):
        with patch("ci_images.subprocess.run", side_effect=subprocess.TimeoutExpired([], 1)):
            with self.assertRaises(RuntimeError):
                ci_images.checked(["docker", "push", "public/image"])

    def run_mocked_build(self, folder, *, fail_smoke=False, publish=False, smoke_host="127.0.0.1", unexpected_bind=False):
        commands = []
        (folder / "deploy").mkdir()
        public_caddyfile = b"http://synthetic.test { respond 200 }\n"
        (folder / "deploy/Caddyfile").write_bytes(public_caddyfile)

        def fake_checked(command, **kwargs):
            commands.append(command)
            if command[:3] == ["git", "rev-parse", "HEAD"]:
                return SHA
            if command[:2] == ["git", "status"]:
                self.assertIn("--untracked-files=normal", command)
                return ""
            env = kwargs.get("env", {})
            self.assertNotIn("CI_REGISTRY_PASSWORD", env)
            self.assertNotIn("GEMINI_API_KEY", env)
            if command[:2] == ["docker", "build"]:
                if "--file" in command:
                    self.assertEqual(command[command.index("--file") + 1], "-")
                    self.assertEqual(kwargs["data"], "FROM caddy:2-alpine\nCOPY deploy/Caddyfile /etc/caddy/Caddyfile\n")
                    context = Path(command[-1])
                    self.assertEqual((context / "deploy/Caddyfile").read_bytes(), public_caddyfile)
                    self.assertEqual(sorted(str(p.relative_to(context)) for p in context.rglob("*") if p.is_file()), ["deploy/Caddyfile"])
                return ""
            if command[:3] == ["python3", "scripts/check_running_stack.py", "--api-url"]:
                if fail_smoke:
                    raise RuntimeError("Синтетическая ошибка smoke")
                return ""
            if command[:3] == ["docker", "image", "inspect"]:
                if "{{json .RepoDigests}}" in command:
                    name = command[-1].split("/")[-1].split(":")[0]
                    return json.dumps([IMAGES[name]])
                return "sha256:" + "c" * 64
            if command[:2] == ["docker", "inspect"]:
                return "sha256:" + "c" * 64
            if command[:2] == ["docker", "compose"] and "up" in command:
                positions = [number for number, item in enumerate(command) if item == "-f"]
                override = Path(command[positions[-1] + 1]).read_text()
                self.assertIn("PUBLIC_ORIGIN: http://" + smoke_host, override)
                self.assertIn("volumes: !reset []", override)
                self.assertIn("-proxy:smoke", override)
                if smoke_host == "docker":
                    self.assertIn("0.0.0.0:18080:80", override)
            if command[:2] == ["docker", "compose"] and "config" in command:
                services = {name: {"volumes": []} for name in ("backend", "frontend", "db", "proxy")}
                if unexpected_bind:
                    services["frontend"]["volumes"] = [{"type": "bind", "source": "/job/checkout", "target": "/app"}]
                return json.dumps({"services": services})
            if command[:2] == ["docker", "compose"] and "ps" in command:
                return "d" * 64
            return ""

        environment = {"CI_REGISTRY_USER": "synthetic-user", "CI_REGISTRY_PASSWORD": "synthetic-password"}
        if smoke_host == "docker":
            environment.update(DOCKER_HOST="tcp://docker:2376", DOCKER_TLS_VERIFY="1", DOCKER_CERT_PATH="/certs/client")
        capture = io.StringIO()
        with patch.dict(os.environ, environment, clear=True), patch("ci_images.ROOT", folder), \
                patch("ci_images.checked", side_effect=fake_checked), redirect_stdout(capture):
            try:
                result = ci_images.build_and_check(SHA, REGISTRY, publish=publish, output=folder / "images.json", smoke_host=smoke_host)
            except RuntimeError:
                if not (fail_smoke or unexpected_bind):
                    raise
                result = None
        self.assertNotIn("synthetic-password", capture.getvalue())
        return result, commands

    def test_build_only_manifest_and_unique_stack_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            result, commands = self.run_mocked_build(folder)
            self.assertTrue(result["smoke_verified"])
            self.assertFalse(result["published"])
            self.assertEqual(json.loads((folder / "images.json").read_text()), result)
            self.assertFalse(any(c[:2] == ["docker", "push"] for c in commands))
            compose = [c for c in commands if c[:2] == ["docker", "compose"]]
            projects = {c[c.index("-p") + 1] for c in compose}
            self.assertEqual(len(projects), 1)
            self.assertTrue(next(iter(projects)).startswith("smartbite-ci-"))
            self.assertIn("down", compose[-1])
            self.assertIn("--volumes", compose[-1])

    def test_failed_smoke_cleans_own_stack_without_publish_or_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            result, commands = self.run_mocked_build(folder, fail_smoke=True, publish=True)
            self.assertIsNone(result)
            self.assertFalse((folder / "images.json").exists())
            self.assertTrue(any("down" in c for c in commands))
            self.assertEqual(commands[-1][:3], ["docker", "image", "rm"])
            self.assertFalse(any(c[:2] in (["docker", "push"], ["docker", "login"]) for c in commands))

    def test_publish_manifest_uses_verified_digests(self):
        with tempfile.TemporaryDirectory() as temporary:
            result, commands = self.run_mocked_build(Path(temporary), publish=True)
            self.assertEqual(result["images"], IMAGES)
            self.assertTrue(result["published"])
            self.assertEqual(sum(c[:2] == ["docker", "push"] for c in commands), 2)

    def test_dind_uses_matching_caddy_host_and_only_its_isolated_port(self):
        with tempfile.TemporaryDirectory() as temporary:
            result, commands = self.run_mocked_build(Path(temporary), smoke_host="docker")
            self.assertTrue(result["smoke_verified"])
            smoke = next(c for c in commands if c[:2] == ["python3", "scripts/check_running_stack.py"])
            self.assertEqual(smoke[-1], "http://docker:18080")
            helper = [c for c in commands if c[:2] == ["docker", "build"] and "--file" in c]
            self.assertEqual(len(helper), 1)
            helper_tag = helper[0][helper[0].index("--tag") + 1]
            self.assertNotIn(helper_tag, result["images"].values())
            self.assertIn(["docker", "image", "rm", helper_tag], commands)

    def test_any_effective_bind_mount_blocks_start_and_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            result, commands = self.run_mocked_build(folder, unexpected_bind=True, publish=True, smoke_host="docker")
            self.assertIsNone(result)
            self.assertFalse((folder / "images.json").exists())
            self.assertFalse(any(c[:2] == ["docker", "compose"] and "up" in c for c in commands))
            self.assertFalse(any(c[:2] == ["docker", "push"] for c in commands))
            self.assertEqual(commands[-1][:3], ["docker", "image", "rm"])

    def test_external_or_unconfirmed_docker_daemon_is_rejected(self):
        for smoke_host, docker_host in (("127.0.0.1", "tcp://example.test:2375"), ("docker", "")):
            with self.subTest(smoke_host=smoke_host), patch.dict(os.environ, {"DOCKER_HOST": docker_host}, clear=True), \
                    patch("ci_images.subprocess.run") as run:
                with self.assertRaises(ValueError):
                    ci_images.build_and_check(SHA, REGISTRY, smoke_host=smoke_host)
                run.assert_not_called()


class ServerReleaseContract(unittest.TestCase):
    """Весь сценарий выпуска работает на временных файлах и фальшивом Docker."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "deploy/backups").mkdir(parents=True)
        (self.root / "scripts").mkdir()
        for name in ("compose.production.yaml", "deploy/compose.egress.yaml", ".env.production", "scripts/backup_database.py"):
            (self.root / name).write_text("")
        self.release_path = self.root / "deploy/compose.release.yaml"
        self.config = {"services": {"backend": {"image": "old-backend", "restart": "unless-stopped"},
                                    "frontend": {"image": "old-frontend"},
                                    "proxy": {"volumes": ["./deploy/Caddyfile:/etc/caddy/Caddyfile:ro"]}}}
        self.original = json.dumps(self.config)
        self.release_path.write_text(self.original)
        self.commands = []
        self.applied = False
        self.backup_valid = True
        self.change_during_backup = False
        self.mutate_during_backup = None
        self.fail_up = False
        self.services = ("backend", "frontend", "db", "proxy", "gemini-egress")
        self.containers = {name: str(index) * 64 for index, name in enumerate(self.services, 1)}

    def tearDown(self):
        self.temporary.cleanup()

    def safe_path(self, value):
        value = str(value)
        if value == "/opt/smartbite" or value.startswith("/opt/smartbite/"):
            return self.root / value.removeprefix("/opt/smartbite").lstrip("/")
        return Path(value)

    def fake_run(self, command, **kwargs):
        self.commands.append(command)
        output = ""
        code = 0
        if command[:2] == ["docker", "compose"]:
            self.assertEqual(command.count("-f"), 3)
            self.assertIn("deploy/compose.egress.yaml", command)
            if "config" in command:
                output = "\n".join(self.services)
            elif "ps" in command:
                name = command[-1]
                output = self.containers[name]
                if self.applied and name in ("backend", "frontend"):
                    output = ("a" if name == "backend" else "b") * 64
            elif "up" in command:
                self.assertEqual(command[-2:], ["backend", "frontend"])
                self.assertIn("--no-deps", command)
                code = 1 if self.fail_up else 0
                self.applied = True
        elif command[:2] == ["docker", "inspect"]:
            if "{{json .State}}" in command:
                output = json.dumps({"Running": True, "Health": {"Status": "healthy"}})
            else:
                output = "sha256:" + "c" * 64
        elif command[:3] == ["docker", "image", "inspect"]:
            output = "sha256:" + "c" * 64
        elif command[:2] == ["python3", "scripts/backup_database.py"]:
            self.assertEqual(command.count("--compose-file"), 3)
            backup = "/opt/smartbite/deploy/backups/smartbite-20261218T220000Z-abcdef01.dump"
            self.safe_path(backup).with_suffix(".json").write_text(json.dumps({"restore_verified": self.backup_valid}))
            if self.change_during_backup:
                self.release_path.write_text("Изменение параллельного оператора")
            if self.mutate_during_backup:
                self.mutate_during_backup()
            output = "Восстановление проверено: " + backup
        return subprocess.CompletedProcess(command, code, output, "synthetic-private-output")

    def run_release(self, candidate=None):
        # JSON служит простым YAML-подмножеством: тесту не нужна внешняя PyYAML.
        parser = SimpleNamespace(safe_load=json.loads, safe_dump=lambda value, **kw: json.dumps(value))
        capture = io.StringIO()
        with patch.dict(sys.modules, {"yaml": parser}), patch("ci_release.Path", side_effect=self.safe_path), \
                patch("ci_release.subprocess.run", side_effect=self.fake_run), redirect_stdout(capture):
            ci_release.release(candidate or payload())
        self.assertNotIn("synthetic-private-output", capture.getvalue())

    def record(self):
        return json.loads((self.root / "deploy/ci-runs/active.json").read_text())

    def test_success_preserves_infrastructure_and_only_replaces_images(self):
        self.run_release()
        expected = copy.deepcopy(self.config)
        for name in ("backend", "frontend"):
            expected["services"][name]["image"] = IMAGES[name]
        self.assertEqual(json.loads(self.release_path.read_text()), expected)
        self.assertEqual(self.record()["stage"], "completed")
        self.assertEqual((self.root / "deploy/ci-runs/123-1.previous-release.yaml").read_text(), self.original)
        self.assertFalse(any("down" in c or "downgrade" in c for c in self.commands))
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release()

    def test_bad_backup_blocks_app_changes_and_all_subsequent_runs(self):
        self.backup_valid = False
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release()
        self.assertEqual(self.release_path.read_text(), self.original)
        self.assertFalse(self.applied)
        self.assertTrue(self.record()["attention_required"])
        self.assertEqual(self.record()["stage"], "backup")
        count = len(self.commands)
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release({**payload(), "run": "124-1"})
        self.assertEqual(len(self.commands), count)

    def test_parallel_operator_change_is_never_overwritten(self):
        self.change_during_backup = True
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release()
        self.assertEqual(self.release_path.read_text(), "Изменение параллельного оператора")
        self.assertFalse(self.applied)

    def assert_config_change_stops(self, name):
        self.mutate_during_backup = lambda: (self.root / name).write_text("synthetic-update")
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release()
        self.assertFalse(self.applied)
        self.assertEqual(self.release_path.read_text(), self.original)
        self.assertTrue(self.record()["attention_required"])

    def test_base_change_during_backup_blocks_apply(self):
        self.assert_config_change_stops("compose.production.yaml")

    def test_egress_change_during_backup_blocks_apply(self):
        self.assert_config_change_stops("deploy/compose.egress.yaml")

    def test_env_change_during_backup_blocks_apply(self):
        self.assert_config_change_stops(".env.production")

    def test_backup_script_change_during_backup_blocks_apply(self):
        self.assert_config_change_stops("scripts/backup_database.py")

    def test_env_replacement_with_same_size_and_mtime_blocks_apply(self):
        target = self.root / ".env.production"
        metadata = target.lstat()

        def replace_env():
            replacement = self.root / "synthetic-replacement.env"
            replacement.touch()
            os.utime(replacement, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
            os.replace(replacement, target)

        self.mutate_during_backup = replace_env
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release()
        self.assertFalse(self.applied)
        self.assertEqual(self.release_path.read_text(), self.original)

    def test_env_symlink_after_backup_blocks_apply(self):
        def replace_env():
            target = self.root / ".env.production"
            alternate = self.root / "synthetic-symlink-target.env"
            alternate.touch()
            target.unlink()
            target.symlink_to(alternate)

        self.mutate_during_backup = replace_env
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release()
        self.assertFalse(self.applied)
        self.assertEqual(self.release_path.read_text(), self.original)

    def test_env_content_is_never_opened(self):
        original_open = Path.open

        def guarded_open(path, *args, **kwargs):
            self.assertNotEqual(path, self.root / ".env.production")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", guarded_open):
            self.run_release()

    def test_failure_after_apply_retains_snapshot_without_automatic_rollback(self):
        self.fail_up = True
        with self.assertRaises(ci_release.ReleaseError):
            self.run_release()
        self.assertEqual(self.record()["stage"], "applying")
        self.assertTrue(self.record()["attention_required"])
        self.assertNotEqual(self.release_path.read_text(), self.original)
        self.assertEqual((self.root / "deploy/ci-runs/123-1.previous-release.yaml").read_text(), self.original)
        self.assertEqual(sum("up" in c for c in self.commands), 1)

    def test_missing_yaml_dependency_never_touches_files(self):
        with patch.dict(sys.modules, {"yaml": None}), patch("ci_release.Path.open") as opened:
            with self.assertRaises(ImportError):
                ci_release.release(payload())
            opened.assert_not_called()


class DeploymentContract(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.manifest = Path(self.temporary.name) / "images.json"
        self.manifest.write_text(json.dumps({"revision": SHA, "published": True,
                                             "smoke_verified": True, "images": IMAGES}))
        self.environment = {"CI_COMMIT_SHA": SHA, "CI_DEFAULT_BRANCH_ALLOWED": "true", "CI_RELEASE_RUN": "123-1",
                            "SMARTBITE_DEPLOY_HOST": "212.8.229.47", "SMARTBITE_DEPLOY_USER": "smartbite",
                            "SMARTBITE_DEPLOY_SSH_KEY": "synthetic-key", "SMARTBITE_DEPLOY_KNOWN_HOSTS": "synthetic-host",
                            "CI_REGISTRY_USER": "synthetic-user", "CI_REGISTRY_PASSWORD": "synthetic-password"}

    def tearDown(self):
        self.temporary.cleanup()

    def test_wrong_commit_branch_host_or_missing_credentials_never_ssh(self):
        for field, value in (("CI_COMMIT_SHA", "b" * 40), ("CI_DEFAULT_BRANCH_ALLOWED", "false"),
                             ("SMARTBITE_DEPLOY_HOST", "example.test; echo bad"), ("SMARTBITE_DEPLOY_SSH_KEY", "")):
            with self.subTest(field=field), patch.dict(os.environ, {**self.environment, field:value}, clear=True):
                with patch("ci_deploy.subprocess.run") as run:
                    with self.assertRaises(ValueError):
                        ci_deploy.deploy(self.manifest, "DEPLOY")
                    run.assert_not_called()

    def test_unpublished_images_never_ssh(self):
        value = json.loads(self.manifest.read_text())
        value["published"] = False
        self.manifest.write_text(json.dumps(value))
        with patch.dict(os.environ, self.environment, clear=True), patch("ci_deploy.subprocess.run") as run:
            with self.assertRaises(ValueError):
                ci_deploy.deploy(self.manifest, "DEPLOY")
            run.assert_not_called()

    def test_ssh_arguments_never_contain_secret_and_files_are_removed(self):
        def fake_ssh(args, **kwargs):
            self.assertNotIn("synthetic-password", " ".join(args))
            self.assertNotIn("synthetic-key", " ".join(args))
            key = Path(args[args.index("-i")+1])
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.key_path = key
            data = json.loads(kwargs["input"])
            self.assertEqual(data["images"], IMAGES)
            self.assertEqual(data["registry_password"], "synthetic-password")
            self.assertIn("StrictHostKeyChecking=yes", args)
            return subprocess.CompletedProcess(args, 0, "", "")
        capture = io.StringIO()
        with patch.dict(os.environ, self.environment, clear=True), patch("ci_deploy.subprocess.run", side_effect=fake_ssh), redirect_stdout(capture):
            ci_deploy.deploy(self.manifest, "DEPLOY")
        self.assertFalse(self.key_path.exists())
        self.assertNotIn("synthetic-password", capture.getvalue())

    def test_remote_failure_is_sanitized_and_never_retried(self):
        result = subprocess.CompletedProcess([], 255, "secret-output", "secret-error")
        with patch.dict(os.environ, self.environment, clear=True), patch("ci_deploy.subprocess.run", return_value=result) as run:
            with self.assertRaises(RuntimeError) as error:
                ci_deploy.deploy(self.manifest, "DEPLOY")
            self.assertNotIn("secret-", str(error.exception))
            self.assertEqual(run.call_count, 1)


class PushDiagnosticsTests(unittest.TestCase):
    def test_registry_messages_map_to_closed_codes(self):
        examples = [
            ("denied: permission_denied: write_package", "registry_permission_denied"),
            ("Requested access to the resource is denied", "registry_permission_denied"),
            ("unexpected status: 403 Forbidden", "registry_permission_denied"),
            ("denied: installation not allowed to Create organization package", "registry_permission_denied"),
            ("insufficient_scope: authorization failed", "registry_permission_denied"),
            ("unauthorized: authentication required", "registry_authentication_failed"),
            ("denied: storage quota exceeded", "registry_quota_exceeded"),
            ("toomanyrequests: retry later", "registry_rate_limited"),
            ("manifest_invalid: rejected", "registry_manifest_rejected"),
            ("blob unknown to registry", "registry_manifest_rejected"),
            ("dial tcp: lookup ghcr.io: no such host", "registry_connection_failed"),
            ("read: connection reset by peer", "registry_connection_failed"),
            ("TLS handshake timeout", "registry_connection_failed"),
            ("unexpected EOF", "registry_connection_failed"),
            ("failed to send request: EOF", "registry_connection_failed"),
            ("EOF", "registry_connection_failed"),
            ("unexpected status: 500 Internal Server Error", "registry_unavailable"),
            ("unexpected status from PUT: 502 Bad Gateway", "registry_unavailable"),
            ("unexpected status: 503 Service Unavailable", "registry_unavailable"),
            ("unexpected HTTP status: 504", "registry_unavailable"),
            ("Unknown private registry message", "registry_push_failed"),
        ]
        for message, expected in examples:
            with self.subTest(expected=expected, message=message):
                self.assertEqual(ci_images.push_failure_code("", message), expected)
                self.assertEqual(ci_images.push_failure_code(message, ""), expected)

    def test_only_tail_of_long_progress_output_is_classified(self):
        self.assertEqual(ci_images.push_failure_code("x" * 100000 + " connection refused", ""), "registry_connection_failed")
        self.assertEqual(ci_images.push_failure_code("permission_denied" + "x" * 100000, ""), "registry_push_failed")
        self.assertEqual(ci_images.push_failure_code(None, None), "registry_push_failed")

    def test_push_error_does_not_disclose_raw_output_or_credentials(self):
        secret = "synthetic-registry-credential-never-print"
        result = SimpleNamespace(returncode=1, stdout="private URL " + secret,
                                 stderr="denied: permission_denied: write_package " + secret)
        with patch("ci_images.subprocess.run", return_value=result) as run:
            with self.assertRaises(RuntimeError) as error:
                ci_images.checked(["docker", "push", "ghcr.io/tor250/smartbite/backend:synthetic"], timeout=30)
        self.assertIn("registry_permission_denied", str(error.exception))
        self.assertNotIn(secret, str(error.exception))
        self.assertNotIn("private URL", str(error.exception))
        self.assertEqual(run.call_count, 1)

    def test_unknown_push_error_still_has_closed_diagnostic(self):
        result = SimpleNamespace(returncode=2, stdout="private synthetic details", stderr="other private details")
        with patch("ci_images.subprocess.run", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "registry_push_failed") as error:
                ci_images.checked(["docker", "push", "synthetic-image"])
        self.assertNotIn("private", str(error.exception))

    def test_timeout_and_missing_command_do_not_trigger_retry_or_raw_exception(self):
        for failure, reason in [
            (subprocess.TimeoutExpired(["docker", "push"], 1, output="private", stderr="private"), "registry_timeout"),
            (FileNotFoundError("private command detail"), "registry_command_unavailable"),
        ]:
            with self.subTest(reason=reason):
                with patch("ci_images.subprocess.run", side_effect=failure) as run:
                    with self.assertRaisesRegex(RuntimeError, reason) as error:
                        ci_images.checked(["docker", "push", "synthetic-image"], timeout=1)
                self.assertNotIn("private", str(error.exception))
                self.assertTrue(error.exception.__suppress_context__)
                self.assertEqual(run.call_count, 1)

    def test_success_and_nonpush_failures_keep_previous_behavior(self):
        with patch("ci_images.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="  success\n", stderr="")):
            self.assertEqual(ci_images.checked(["docker", "push", "synthetic-image"]), "success")
        result = SimpleNamespace(returncode=1, stdout="synthetic-secret", stderr="synthetic-secret")
        with patch("ci_images.subprocess.run", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "docker login ghcr.io") as error:
                ci_images.checked(["docker", "login", "ghcr.io"], data="synthetic-secret")
        self.assertNotIn("synthetic-secret", str(error.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
