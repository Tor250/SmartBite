import importlib.util
import json
import stat
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlencode

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("gemini_egress_test", ROOT / "scripts/gemini_egress.py")
egress = importlib.util.module_from_spec(spec)
spec.loader.exec_module(egress)


def link(**params):
    query = {"type": "xhttp", "security": "reality", "sni": "synthetic.example.test",
             "pbk": "A" * 43, "sid": "0123456789abcdef", "path": "/synthetic", "encryption": "none"}
    query.update(params)
    return "vless://00000000-0000-4000-8000-000000000001@synthetic.example.test:443?" + urlencode(query)


def test_vless_xhttp_reality_preserves_transport_and_uses_verified_server():
    result = egress.outbound_from_vless(link(extra=json.dumps({"mode": "packet-up", "xPaddingBytes": "100-1000"})))
    assert result["settings"]["port"] == 443
    stream = result["streamSettings"]
    assert stream["network"] == "xhttp"
    assert stream["realitySettings"]["password"] == "A" * 43
    assert stream["xhttpSettings"] == {"path": "/synthetic", "host": "", "mode": "packet-up",
                                       "extra": {"xPaddingBytes": "100-1000"}}


def test_vless_tcp_tls_preserves_sni_alpn_and_flow():
    result = egress.outbound_from_vless(link(type="tcp", security="tls", alpn="h2,http/1.1", flow="xtls-rprx-vision"))
    assert result["settings"]["flow"] == "xtls-rprx-vision"
    assert result["streamSettings"]["tlsSettings"]["allowInsecure"] is False
    assert result["streamSettings"]["tlsSettings"]["alpn"] == ["h2", "http/1.1"]


@pytest.mark.parametrize("params", [
    {"security": "none"}, {"type": "unknown"}, {"pbk": "synthetic-secret"},
    {"sid": "abc"}, {"sid": "zz"}, {"sni": ""}, {"flow": "xtls-rprx-vision"},
    {"extra": "[]"}, {"extra": "not-json"}, {"extra": '{"downloadSettings": {}}'},
    {"mode": "unknown"}, {"extra": '{"mode": "unknown"}'},
    {"x_padding_bytes": "synthetic-secret"}, {"allowInsecure": "1"},
])
def test_invalid_vless_parameters_do_not_expose_input(params):
    with pytest.raises(ValueError) as error:
        egress.outbound_from_vless(link(**params))
    assert "synthetic-secret" not in str(error.value)


@pytest.mark.parametrize("value", [None, "", "synthetic-secret", "https://synthetic-secret", "vless://bad@host:invalid"])
def test_invalid_vless_uri_does_not_expose_input(value):
    with pytest.raises(ValueError) as error:
        egress.outbound_from_vless(value)
    assert "synthetic-secret" not in str(error.value)


def test_private_config_file_is_not_overwritten_or_printed(tmp_path, capsys):
    source, target = tmp_path / "link", tmp_path / "private.json"
    source.write_text(link())
    args = ["--input", str(source), "--output", str(target)]
    assert egress.main(args) == 0
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    before = target.read_bytes()
    assert json.loads(before)["routing"]["rules"][0]["port"] == "443"
    assert egress.main(args) == 1
    assert target.read_bytes() == before
    assert "00000000-0000-4000-8000-000000000001" not in capsys.readouterr().out


@pytest.fixture
def outbound():
    return {"protocol": "vless", "tag": "source",
            "settings": {"vnext": [{"address": "synthetic.example.test", "port": 443,
                                     "users": [{"id": "00000000-0000-4000-8000-000000000001", "encryption": "none"}]}]},
            "streamSettings": {"network": "tcp", "security": "tls",
                               "tlsSettings": {"serverName": "synthetic.example.test"}}}


def test_proxy_only_allows_exact_gemini_host_on_https(outbound):
    before = deepcopy(outbound)
    config = egress.build_config(outbound)
    assert outbound == before
    assert config["outbounds"][0]["protocol"] == "blackhole"
    assert config["outbounds"][1]["tag"] == "vless"
    allow, deny = config["routing"]["rules"]
    assert allow["domain"] == ["full:generativelanguage.googleapis.com"]
    assert allow["port"] == "443"
    assert allow["network"] == "tcp"
    assert deny["outboundTag"] == "blocked"
    assert config["log"]["access"] == "none"
    assert config["log"]["error"] == "none"
    assert not config["inbounds"][0]["settings"]["allowTransparent"]


@pytest.mark.parametrize("security", ["tls", "reality"])
def test_proxy_supports_encrypted_vless_transports(outbound, security):
    outbound["streamSettings"]["security"] = security
    assert egress.build_config(outbound)["outbounds"][1]["streamSettings"]["security"] == security


@pytest.mark.parametrize("value", [None, [], {}, {"protocol": "freedom"}, {"protocol": "synthetic-secret"}])
def test_proxy_rejects_other_outbounds_without_exposing_values(value):
    with pytest.raises(ValueError) as error:
        egress.build_config(value)
    assert "synthetic-secret" not in str(error.value)


@pytest.mark.parametrize("change", [
    {"proxySettings": {"tag": "synthetic-secret"}},
    {"settings": {}},
    {"streamSettings": None},
    {"streamSettings": {"security": "none"}},
    {"streamSettings": {"security": []}},
    {"streamSettings": {"security": "tls", "sockopt": {"mark": 1}}},
    {"streamSettings": {"security": "tls", "tlsSettings": {"allowInsecure": True}}},
    {"streamSettings": {"security": "tls", "tlsSettings": {"allowInsecure": "false"}}},
])
def test_proxy_rejects_unencrypted_or_system_routing_settings(outbound, change):
    outbound.update(change)
    with pytest.raises(ValueError) as error:
        egress.build_config(outbound)
    assert "synthetic-secret" not in str(error.value)


def test_proxy_compose_does_not_expose_ports_or_share_frontend_network():
    config = yaml.safe_load((ROOT / "deploy/compose.egress.yaml").read_text())
    proxy = config["services"]["gemini-egress"]
    assert proxy["image"] == egress.XRAY_IMAGE
    assert not proxy.get("ports")
    assert proxy["cap_drop"] == ["ALL"]
    assert proxy["read_only"] is True
    assert proxy["security_opt"] == ["no-new-privileges:true"]
    assert "network_mode" not in proxy and "devices" not in proxy and "privileged" not in proxy
    assert config["networks"]["gemini-link"]["internal"] is True
    assert set(config["services"]) == {"backend", "gemini-egress"}
    assert set(proxy["networks"]) == {"gemini-link", "gemini-out"}
    assert config["services"]["backend"]["environment"] == {
        "SMARTBITE_GEMINI_PROXY_URL": "http://gemini-egress:3128",
    }
    mount, = proxy["volumes"]
    assert mount["read_only"] is True and mount["bind"]["create_host_path"] is False
