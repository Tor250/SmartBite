import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml


path = Path(__file__).resolve().parents[2] / "scripts" / "check_vps_config.py"
spec = importlib.util.spec_from_file_location("smartbite_vps_config_test", path)
vps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vps)


def test_preview_only_opens_loopback_and_keeps_real_services():
    # Предпросмотр не должен подменять генератор или постоянную PostgreSQL.
    preview = Path(__file__).resolve().parents[2] / "deploy" / "compose.preview.yaml"
    config = yaml.load(preview.read_text(), Loader=yaml.BaseLoader)
    assert set(config["services"]) == {"backend", "proxy"}
    assert config["services"]["backend"]["environment"] == {
        "SMARTBITE_CORS_ORIGINS": "http://localhost:3002",
    }
    assert config["services"]["proxy"] == {
        "environment": {"PUBLIC_ORIGIN": "http://localhost"},
        "ports": ["127.0.0.1:8080:80"],
    }


@pytest.fixture
def config():
    origin = "https://smartbite.example.test"
    password = "ab" * 32
    return {"services": {
        "db": {"environment": {"POSTGRES_PASSWORD": password}},
        "backend": {"environment": {
            "DATABASE_URL": f"postgresql+psycopg://smartbite:{password}@db:5432/smartbite",
            "SMARTBITE_CORS_ORIGINS": origin,
            "SMARTBITE_EMAIL_CODE_SECRET": "synthetic-independent-email-code-secret",
            "GEMINI_API_KEY": "synthetic-api-key",
            "SMARTBITE_SMTP_USERNAME": "synthetic@example.test",
            "SMARTBITE_SMTP_PASSWORD": "synthetic-app-password",
            "SMARTBITE_SMTP_HOST": "smtp.example.test",
            "SMARTBITE_SMTP_PORT": "465",
            "SMARTBITE_SMTP_TLS": "ssl",
        }},
        "frontend": {"build": {"args": {"NEXT_PUBLIC_API_URL": origin}}},
        "proxy": {"environment": {"PUBLIC_ORIGIN": origin, "ACME_EMAIL": "owner@example.test"}},
    }, "networks": {"data": {"internal": True}}}


def test_complete_vps_config_is_valid(config):
    assert vps.validate(config) == []
    config["services"]["frontend"]["build"]["args"]["NEXT_PUBLIC_API_URL"] = ""
    assert vps.validate(config) == []


@pytest.mark.parametrize("origin", [
    "http://smartbite.example.test", "https://smartbite.example.test/",
    "https://smartbite.example.test/api", "https://localhost",
    "https://user:password@smartbite.example.test", "https://smartbite.example.test?query=1",
    "https://smartbite.example.test:invalid", "https://smartbite.example.test\n",
])
def test_vps_origin_must_be_https_without_path_or_credentials(config, origin):
    config["services"]["proxy"]["environment"]["PUBLIC_ORIGIN"] = origin
    assert any("PUBLIC_ORIGIN" in error for error in vps.validate(config))


@pytest.mark.parametrize("service", ["db", "backend", "frontend"])
def test_vps_does_not_expose_internal_services(config, service):
    config["services"][service]["ports"] = [{"target": 5432, "published": "5432"}]
    assert any(f"Порт {service}" in error for error in vps.validate(config))


def test_vps_rejects_mismatched_address_and_database(config):
    config["services"]["frontend"]["build"]["args"]["NEXT_PUBLIC_API_URL"] = "http://localhost:8000"
    config["services"]["backend"]["environment"]["DATABASE_URL"] = "sqlite:///local.db"
    errors = vps.validate(config)
    assert any("Адреса" in error for error in errors)
    assert any("DATABASE_URL" in error for error in errors)


def test_vps_requires_separate_secrets_and_internal_database_network(config):
    backend = config["services"]["backend"]["environment"]
    backend["SMARTBITE_EMAIL_CODE_SECRET"] = config["services"]["db"]["environment"]["POSTGRES_PASSWORD"]
    config["networks"]["data"]["internal"] = False
    errors = vps.validate(config)
    assert any("отдельный случайный секрет" in error for error in errors)
    assert any("внутренней" in error for error in errors)


def test_only_explicit_demo_check_allows_missing_provider_and_mail(config):
    backend = config["services"]["backend"]["environment"]
    backend["GEMINI_API_KEY"] = ""
    backend["SMARTBITE_SMTP_USERNAME"] = ""
    backend["SMARTBITE_SMTP_PASSWORD"] = ""
    assert len(vps.validate(config)) == 2
    assert vps.validate(config, allow_demo=True) == []
    backend["SMARTBITE_SMTP_USERNAME"] = "synthetic@example.test"
    assert any("SMTP" in error for error in vps.validate(config, allow_demo=True))


def test_vps_checks_key_of_selected_provider(config):
    backend = config["services"]["backend"]["environment"]
    backend["SMARTBITE_GENERATOR_ADAPTER"] = "app.qwen_adapter:create_client"
    assert any("генератор" in error for error in vps.validate(config))
    backend["DASHSCOPE_API_KEY"] = "synthetic-qwen-key"
    assert vps.validate(config) == []


@pytest.mark.parametrize("field,value", [
    ("SMARTBITE_SMTP_TLS", "none"), ("SMARTBITE_SMTP_HOST", ""),
    ("SMARTBITE_SMTP_PORT", "invalid"), ("SMARTBITE_EMAIL_CODE_SECRET", "short"),
])
def test_vps_rejects_incomplete_or_unencrypted_mail(config, field, value):
    config["services"]["backend"]["environment"][field] = value
    assert vps.validate(config)


def test_vps_config_errors_never_print_compose_output_or_secrets(monkeypatch, capsys):
    monkeypatch.setattr(vps.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        returncode=1, stdout="synthetic-secret", stderr="synthetic-secret",
    ))
    assert vps.main(["--env-file", "synthetic.env"]) == 1
    assert "synthetic-secret" not in capsys.readouterr().out


def test_vps_reads_actual_resolved_compose_config(monkeypatch, config):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=json.dumps(config))

    monkeypatch.setattr(vps.subprocess, "run", run)
    assert vps.read_config("synthetic.env") == config
    assert calls[0][0][-3:] == ["config", "--format", "json"]
    assert calls[0][1]["capture_output"] is True


@pytest.mark.parametrize("output", ["not-json", "[]"])
def test_vps_rejects_invalid_compose_output(monkeypatch, output):
    monkeypatch.setattr(vps.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=output))
    with pytest.raises(ValueError, match="некорректный формат"):
        vps.read_config("synthetic.env")
