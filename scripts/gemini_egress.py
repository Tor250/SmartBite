"""Изолированная конфигурация Xray для HTTPS-запросов к Gemini."""

from copy import deepcopy
import argparse
import base64
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID


GEMINI_HOST = "generativelanguage.googleapis.com"
XRAY_IMAGE = "ghcr.io/xtls/xray-core:26.11.9@sha256:d42420dca2014cbd06e24daad8a039b455b7d9e905cda1cf871254cfffda2149"


def outbound_from_vless(value):
    """Разбирает ссылку без запуска команд, сетевых запросов и вывода реквизитов."""
    try:
        return _parse_vless(value)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("VLESS-ссылка некорректна или содержит неподдерживаемые параметры.") from None


def _parse_vless(value):
    if not isinstance(value, str) or len(value) > 16000:
        raise ValueError()
    uri = urlsplit(value.strip())
    if uri.scheme != "vless" or not uri.hostname or not uri.username or uri.password or uri.path not in ("", "/"):
        raise ValueError()
    port = uri.port or 443
    if not 1 <= port <= 65535:
        raise ValueError()
    identity = str(UUID(unquote(uri.username)))
    query = parse_qs(uri.query, keep_blank_values=True)
    supported = {"type", "security", "encryption", "flow", "sni", "fp", "pbk", "sid", "spx", "alpn",
                 "host", "path", "mode", "extra", "x_padding_bytes", "support-x25519mlkem768"}
    if set(query) - supported or any(len(items) != 1 for items in query.values()):
        raise ValueError()
    q = {key: items[0] for key, items in query.items()}
    if any(any(c in item for c in "\r\n\x00") for item in q.values()):
        raise ValueError()
    network = q.get("type", "tcp")
    security = q.get("security")
    if network not in ("tcp", "raw", "xhttp") or security not in ("tls", "reality"):
        raise ValueError()
    if q.get("encryption", "none") != "none":
        raise ValueError()
    settings = {"address": uri.hostname, "port": port, "id": identity, "encryption": "none"}
    if q.get("flow"):
        if network == "xhttp" or q["flow"] not in ("xtls-rprx-vision", "xtls-rprx-vision-udp443"):
            raise ValueError()
        settings["flow"] = q["flow"]
    stream = {"network": network, "security": security}
    if security == "reality":
        key = q["pbk"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}=?", key):
            raise ValueError()
        if len(base64.b64decode(key + "=" * (-len(key) % 4), altchars=b"-_", validate=True)) != 32:
            raise ValueError()
        sid = q.get("sid", "")
        if len(sid) > 16 or len(sid) % 2 or not re.fullmatch(r"[0-9a-fA-F]*", sid) or not q.get("sni"):
            raise ValueError()
        stream["realitySettings"] = {"serverName": q["sni"], "fingerprint": q.get("fp") or "chrome",
                                     "password": key, "shortId": sid, "spiderX": q.get("spx", "/")}
    else:
        stream["tlsSettings"] = {"serverName": q.get("sni") or uri.hostname, "allowInsecure": False}
        if q.get("fp"):
            stream["tlsSettings"]["fingerprint"] = q["fp"]
        if q.get("alpn"):
            stream["tlsSettings"]["alpn"] = q["alpn"].split(",")
    if network == "xhttp":
        mode = q.get("mode") or "auto"
        if mode not in ("auto", "packet-up", "stream-up", "stream-one"):
            raise ValueError()
        extra = json.loads(q.get("extra") or "{}")
        if not isinstance(extra, dict) or set(extra) - {"mode", "xPaddingBytes"}:
            raise ValueError()
        if "mode" in extra:
            extra_mode = extra.pop("mode")
            if extra_mode not in ("auto", "packet-up", "stream-up", "stream-one"):
                raise ValueError()
            if not q.get("mode"):
                mode = extra_mode
        if q.get("x_padding_bytes") and "xPaddingBytes" not in extra:
            extra["xPaddingBytes"] = q["x_padding_bytes"]
        padding = extra.get("xPaddingBytes")
        if padding is not None and not re.fullmatch(r"\d{1,5}(?:-\d{1,5})?", str(padding)):
            raise ValueError()
        stream["xhttpSettings"] = {"path": q.get("path") or "/", "host": q.get("host", ""),
                                   "mode": mode, "extra": extra}
    return {"protocol": "vless", "settings": settings, "streamSettings": stream}


def build_config(outbound):
    """Принимает подготовленный VLESS outbound; реквизиты не попадают в ошибки."""
    if not isinstance(outbound, dict) or outbound.get("protocol") != "vless":
        raise ValueError("Для исходящего соединения требуется конфигурация VLESS.")
    if set(outbound) - {"tag", "protocol", "settings", "streamSettings"}:
        raise ValueError("Конфигурация содержит неподдерживаемые параметры соединения.")
    stream = outbound.get("streamSettings", {})
    if not isinstance(stream, dict) or stream.get("security") not in ("tls", "reality"):
        raise ValueError("Для VLESS требуется TLS или REALITY.")
    if "sockopt" in stream:
        raise ValueError("Изменение системной маршрутизации не поддерживается.")
    tls = stream.get("tlsSettings", {})
    if not isinstance(tls, dict) or tls.get("allowInsecure", False) is not False:
        raise ValueError("Проверка TLS-сертификата должна оставаться включённой.")
    if not isinstance(outbound.get("settings"), dict) or not outbound["settings"]:
        raise ValueError("Не заполнены параметры исходящего соединения.")
    secured = deepcopy(outbound)
    secured["tag"] = "vless"
    return {
        "log": {"access": "none", "error": "none", "loglevel": "none", "dnsLog": False},
        "inbounds": [{"tag": "gemini-http", "listen": "0.0.0.0", "port": 3128,
                      "protocol": "http", "settings": {"allowTransparent": False}}],
        "outbounds": [{"tag": "blocked", "protocol": "blackhole", "settings": {}}, secured],
        "routing": {"domainStrategy": "AsIs", "rules": [
            {"type": "field", "inboundTag": ["gemini-http"],
             "domain": ["full:" + GEMINI_HOST], "port": "443", "network": "tcp", "outboundTag": "vless"},
            {"type": "field", "inboundTag": ["gemini-http"], "outboundTag": "blocked"},
        ]},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path(".env.vless"))
    parser.add_argument("--output", type=Path, default=Path(".env.xray.json"))
    args = parser.parse_args(argv)
    try:
        config = build_config(outbound_from_vless(args.input.read_text()))
        descriptor = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as target:
            json.dump(config, target, ensure_ascii=False)
            target.write("\n")
    except (OSError, ValueError):
        print("Конфигурация не создана: проверьте ссылку и путь нового файла. Реквизиты не выводятся.")
        return 1
    print("Конфигурация создана с правами 600; разрешён только HTTPS к Gemini.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
