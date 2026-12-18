from pathlib import Path
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[2]


def config():
    return yaml.safe_load((ROOT / "deploy/compose.development.yaml").read_text())


def test_development_stack_is_separate_and_has_no_persistent_database():
    settings = config()
    assert settings["name"] == "smartbite-dev-checks"
    assert "volumes" not in settings
    assert settings["networks"]["checks"]["internal"] is True
    database = settings["services"]["db-test"]
    assert "volumes" not in database
    assert "/var/lib/postgresql/data:size=192m" in database["tmpfs"]
    assert database["environment"]["POSTGRES_DB"] == "smartbite_test"


def test_only_test_proxy_opens_a_loopback_port():
    settings = config()
    for name, service in settings["services"].items():
        assert "env_file" not in service
        assert not service.get("privileged", False)
        if name == "browser-tests":
            assert service["network_mode"] == "service:test-proxy"
            assert service["environment"]["SMARTBITE_TEST_WEB_URL"] == "http://localhost"
        else:
            assert "network_mode" not in service
        if name == "test-proxy":
            assert service["ports"] == ["127.0.0.1:18080:80"]
        else:
            assert "ports" not in service


def test_backend_checks_cannot_use_real_mail_or_models():
    for name in ("sqlite-tests", "postgres-tests", "test-api"):
        env = config()["services"][name]["environment"]
        for key in ("GEMINI_API_KEY", "DASHSCOPE_API_KEY", "SMARTBITE_GENERATOR_ADAPTER", "SMARTBITE_SMTP_USERNAME", "SMARTBITE_SMTP_PASSWORD"):
            assert env[key] == ""
        assert "synthetic" in env["SMARTBITE_EMAIL_CODE_SECRET"]
        assert {"http://localhost:3000", "http://localhost:3001", "http://test-proxy", "http://localhost:3003"}.issubset(set(env["SMARTBITE_CORS_ORIGINS"].split(",")))
    assert config()["services"]["test-api"]["environment"]["SMARTBITE_BROWSER_TESTS"] == "1"


def test_postgres_checks_apply_and_compare_migrations_before_tests():
    command = config()["services"]["postgres-tests"]["command"][-1]
    assert command.index("alembic upgrade head") < command.index("alembic check") < command.index("pytest")
    assert "@db-test:5432/smartbite_test" in config()["services"]["postgres-tests"]["environment"]["DATABASE_URL"]


def test_playwright_package_matches_browser_image():
    source = (ROOT / "deploy/Dockerfile.browser-test").read_text()
    assert "playwright:v1.66.0-noble" in source
    assert "playwright@1.66.0" in source
    assert "SMARTBITE_CHROME_PATH=bundled" in source


def test_build_context_excludes_runtime_secrets_and_databases():
    ignores = (ROOT / ".dockerignore").read_text().splitlines()
    for pattern in ("**/.env", "**/.env.*", "**/*.db", "**/*.db-*", "**/*.key", "deploy/backups", "deploy/test-results"):
        assert pattern in ignores


def test_development_command_refuses_checkout_without_marker(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "development.sh").write_bytes((ROOT / "scripts/development.sh").read_bytes())
    result = subprocess.run(["sh", str(scripts / "development.sh"), "status"], capture_output=True, text=True)
    assert result.returncode == 2
    assert "Нужна отдельная копия" in result.stderr


def test_development_command_refuses_production_even_with_marker(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "development.sh").write_bytes((ROOT / "scripts/development.sh").read_bytes())
    (tmp_path / ".smartbite-development").touch()
    (tmp_path / ".env.production").write_text("synthetic-only")
    result = subprocess.run(["sh", str(scripts / "development.sh"), "backend"], capture_output=True, text=True)
    assert result.returncode == 2
    assert "Нужна отдельная копия" in result.stderr
