"""Статические guards мониторинга; не заменяют runtime/promtool/PromQL-приёмку."""
import configparser
import json
from pathlib import Path
import re
import yaml

ROOT = Path(__file__).resolve().parents[2]
MON = ROOT / "deploy/monitoring"

def compose():
    return yaml.safe_load((ROOT / "deploy/compose.monitoring.yaml").read_text())

def ini():
    config = configparser.ConfigParser(interpolation=None)
    config.read_string((MON / "grafana.ini").read_text())
    return config

def dashboard():
    return json.loads((MON / "dashboards/smartbite-snapshot.json").read_text())

def test_profile_preserves_app_and_never_publishes_metrics():
    value = compose()
    assert set(value["services"]) == {"metrics-exporter", "prometheus", "grafana"}
    assert value["networks"] == {"monitoring": {"internal": True}}
    assert set(value["volumes"]) == {"monitoring_prometheus_data", "monitoring_grafana_data"}
    base = yaml.safe_load((ROOT / "compose.production.yaml").read_text())
    assert base["networks"]["data"]["internal"] is True
    services = value["services"]
    assert services["grafana"]["ports"] == ["127.0.0.1:13000:3000"]
    assert not services["prometheus"].get("ports") and not services["metrics-exporter"].get("ports")
    for item in services.values():
        assert item["profiles"] == ["monitoring"]
        assert not item.get("build") and not item.get("privileged")
        assert "network_mode" not in item and "pid" not in item and not item.get("env_file")
        assert item["read_only"] is True and item["init"] is True
        assert item["cap_drop"] == ["ALL"] and item["security_opt"] == ["no-new-privileges:true"]
        assert int(item["user"].split(":")[0]) > 0
        assert all(all(flag in mount for flag in ("noexec", "nosuid", "nodev")) for mount in item["tmpfs"])

def test_budgets_and_mounts_are_bounded_and_owned():
    value = compose()
    caps = {"metrics-exporter": ("192m", .25, 64), "prometheus": ("256m", .5, 64), "grafana": ("256m", .5, 128)}
    for name, (memory, cpus, pids) in caps.items():
        item = value["services"][name]
        assert (item["mem_limit"], item["cpus"], item["pids_limit"]) == (memory, cpus, pids)
        assert item["stop_grace_period"] == "30s"
        for mount in item.get("volumes", []):
            source = mount.split(":")[0]
            assert source in value["volumes"] or source.startswith("./deploy/monitoring/")
            assert not source.startswith("./") or mount.endswith(":ro")
            assert "docker.sock" not in mount and ".env" not in mount

def test_exporter_receives_only_database_and_isolated_networks():
    services = compose()["services"]
    item = services["metrics-exporter"]
    assert item["image"] == "smartbite-backend:20261219-social-monitoring" and item["pull_policy"] == "never"
    assert item["command"] == ["python", "-m", "app.metrics_exporter"]
    assert set(item["networks"]) == {"monitoring", "data"}
    assert set(item["environment"]) == {"DATABASE_URL", "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED"}
    assert "${POSTGRES_PASSWORD:?" in item["environment"]["DATABASE_URL"]
    assert item["environment"]["DATABASE_URL"].endswith("@db:5432/smartbite")
    for name in ("grafana", "prometheus"):
        assert services[name]["networks"] == ["monitoring"]
        assert set(services[name]["environment"]) == {"GOMAXPROCS", "GOMEMLIMIT"}

def test_official_images_have_version_and_verified_manifest_pin():
    lock = json.loads((MON / "images.lock.json").read_text())
    assert lock["checked_on"] == "2026-12-19"
    for name, repo in {"prometheus": "prom/prometheus", "grafana": "grafana/grafana"}.items():
        image = lock["images"][name]
        assert image["repository"] == repo
        assert re.fullmatch(r"v?\d+\.\d+\.\d+", image["version"])
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", image["index_digest"])
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", image["linux_amd64_digest"])
        assert image["reference"] == repo + ":" + image["version"] + "@" + image["index_digest"]
        assert compose()["services"][name]["image"] == image["reference"]
        assert "latest" not in image["reference"] and "grafana-oss" not in image["reference"]

def test_grafana_has_viewer_only_no_initial_admin_no_password_or_signup():
    value = ini()
    assert value.getboolean("security", "disable_initial_admin_creation")
    assert value.getboolean("database", "ensure_default_org_and_user")
    assert not value.has_option("security", "admin_user") and not value.has_option("security", "admin_password")
    assert value.get("security", "secret_key") == "$__file{/var/lib/grafana/.smartbite-secret}"
    assert value.get("security", "data_source_proxy_whitelist") == "prometheus:9090"
    assert not value.getboolean("security", "allow_embedding")
    assert value.getboolean("auth", "disable_login_form") and not value.getboolean("auth.basic", "enabled")
    assert value.getboolean("auth.anonymous", "enabled") and value.get("auth.anonymous", "org_role") == "Viewer"
    assert value.get("auth.anonymous", "org_name") == "Main Org."
    assert value.get("server", "domain") == "127.0.0.1"
    assert value.get("server", "root_url") == "http://127.0.0.1:13000/"
    assert all(not value.getboolean("users", key) for key in ("allow_sign_up", "allow_org_create", "viewers_can_edit", "editors_can_admin"))

def test_updates_telemetry_alerts_and_external_plugins_are_disabled():
    value = ini()
    groups = {
        "analytics": ("reporting_enabled", "check_for_updates", "check_for_plugin_updates", "feedback_links_enabled"),
        "plugins": ("plugin_admin_enabled", "plugin_admin_external_manage_enabled", "preinstall_auto_update", "public_key_retrieval_on_startup"),
        "unified_alerting": ("enabled",), "news": ("news_feed_enabled",),
    }
    for section, keys in groups.items():
        assert all(not value.getboolean(section, key) for key in keys)
    assert value.getboolean("plugins", "preinstall_disabled")
    assert value.getboolean("plugins", "public_key_retrieval_disabled")
    assert all(value.get("plugins", key) == "" for key in ("preinstall", "preinstall_sync", "allow_loading_unsigned_plugins"))
    source = (MON / "grafana-entrypoint.sh").read_text()
    assert "umask 077" in source and "/dev/urandom" in source and "base64" in source
    assert 'chmod 600 "$secret_file"' in source and "exec /run.sh" in source
    assert '[ -L "$secret_file" ]' in source and '[ ! -f "$secret_file" ]' in source
    assert "unset grafana_key" in source
    assert not re.search(r"\b(curl|wget|apk|apt|pip|npm)\b", source)
    assert not re.search(r"GF_SECURITY_ADMIN_PASSWORD|GF_INSTALL_PLUGINS|printenv", source)

def test_prometheus_scrape_is_static_bounded_and_has_no_admin_or_remote_write():
    value = yaml.safe_load((MON / "prometheus.yml").read_text())
    assert value["global"]["scrape_interval"] == "30s" and value["global"]["scrape_timeout"] == "5s"
    assert len(value["scrape_configs"]) == 1
    job = value["scrape_configs"][0]
    assert job["job_name"] == "smartbite-reports" and job["static_configs"] == [{"targets": ["metrics-exporter:9108"]}]
    assert job["metrics_path"] == "/metrics" and job["scheme"] == "http" and job["honor_labels"] is False
    assert (job["sample_limit"], job["label_limit"], job["label_value_length_limit"]) == (2000, 12, 100)
    assert not any(key in value for key in ("remote_read", "remote_write", "alerting"))
    assert not any(key.endswith("_sd_configs") or key in {"authorization", "basic_auth", "oauth2"} for key in job)
    rules = job["metric_relabel_configs"]
    assert rules[0]["action"] == "keep" and rules[0]["source_labels"] == ["__name__"]
    assert rules[1]["action"] == "labelkeep"
    assert set(rules[1]["regex"].split("|")) == {"__name__", "quantile", "code", "type", "operation", "mode", "provider", "outcome", "action", "job", "instance"}
    command = compose()["services"]["prometheus"]["command"]
    assert "--storage.tsdb.retention.time=7d" in command and "--storage.tsdb.retention.size=512MB" in command
    assert "--query.max-concurrency=2" in command and "--query.timeout=10s" in command
    assert not any(flag in " ".join(command) for flag in ("enable-admin-api", "enable-lifecycle", "enable-remote-write-receiver"))

def test_provisioned_assets_use_readonly_local_datasource_and_no_credentials():
    value = yaml.safe_load((MON / "provisioning/datasources/prometheus.yaml").read_text())
    assert value["apiVersion"] == 1 and len(value["datasources"]) == 1
    item = value["datasources"][0]
    assert item["type"] == "prometheus" and item["uid"] == "smartbite-prometheus"
    assert item["url"] == "http://prometheus:9090" and item["access"] == "proxy"
    assert item["isDefault"] is True and item["editable"] is False and item["basicAuth"] is False and "secureJsonData" not in item
    provider = yaml.safe_load((MON / "provisioning/dashboards/smartbite.yaml").read_text())["providers"][0]
    assert provider["allowUiUpdates"] is False and provider["options"]["path"] == "/etc/grafana/provisioned-dashboards"
    value = dashboard()
    assert value["uid"] == "smartbite-daily-snapshot" and value["editable"] is False
    assert value["timezone"] == "Europe/Moscow" and value["refresh"] == "30s"
    assert value["templating"]["list"] == [] and value["links"] == []

def test_queries_use_only_snapshot_gauges_no_rates_period_label_or_zero_fallback():
    allowed = {"requests", "successful_requests", "success_ratio", "latency_seconds", "provider_attempts",
               "http_responses", "token_count", "operations", "activity", "last_success_timestamp_seconds",
               "snapshot_age_seconds", "read_success"}
    for panel in dashboard()["panels"]:
        if panel["type"] == "text":
            continue
        assert panel["type"] in {"stat", "timeseries", "table"}
        assert panel["datasource"] == {"type": "prometheus", "uid": "smartbite-prometheus"}
        assert panel["fieldConfig"]["defaults"]["noValue"] == "Нет данных"
        if panel["type"] == "timeseries":
            assert panel["fieldConfig"]["defaults"]["custom"]["spanNulls"] is False
        for target in panel["targets"]:
            expr = target["expr"]
            assert not re.search(r"\b(rate|irate|increase|delta|idelta|histogram_quantile)\s*\(", expr)
            assert not re.search(r"\bor\s+(?:on\s*\([^)]*\)\s*)?vector\s*\(\s*0\s*\)", expr)
            assert not re.search(r"\bperiod\s*=", expr)
            assert set(re.findall(r"\bsmartbite_report_([a-z_]+)", expr)) <= allowed
            assert not any(label in expr for label in ("email", "user_id", "request_id", "session_id", "recipe_id"))
            if panel["type"] == "stat":
                assert target["instant"] is True and target["range"] is False

def test_business_gates_keep_health_errors_visible_and_explain_limits():
    business = {"requests", "successful_requests", "success_ratio", "latency_seconds", "provider_attempts",
                "http_responses", "token_count", "operations", "activity"}
    for panel in dashboard()["panels"]:
        for target in panel.get("targets", []):
            expr = target["expr"]
            if set(re.findall(r"\bsmartbite_report_([a-z_]+)", expr)) & business:
                assert 'up{job="smartbite-reports"} == 1' in expr
                assert 'smartbite_report_read_success{job="smartbite-reports"} == 1' in expr
                assert 'smartbite_report_snapshot_age_seconds{job="smartbite-reports"} <= 120' in expr
            else:
                assert " and on(" not in expr
    notes = "\n".join(panel.get("options", {}).get("content", "") for panel in dashboard()["panels"])
    assert "00:00 МСК" in notes and "Europe/Moscow" in notes
    assert "история не восстанавливается" in notes and "не конверсия" in notes and "D7 не измерено" in notes
