"""Проверяет изоляцию Xray с поддельным VLESS-сервером без внешних запросов."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

from gemini_egress import XRAY_IMAGE, build_config


PEER = r'''
import http.server, json, socket, threading
count = 0
lock = threading.Lock()
def accept():
    global count
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(('0.0.0.0', 2443)); server.listen()
        while True:
            connection, _ = server.accept()
            with lock: count += 1
            connection.close()
class Counter(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        with lock: data = json.dumps({'count': count}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(data)
    def log_message(self, *_): pass
threading.Thread(target=accept, daemon=True).start()
http.server.HTTPServer(('0.0.0.0', 8081), Counter).serve_forever()
'''


CLIENT = r'''
import json, socket, sys, time, urllib.request
proxy, peer = sys.argv[1:]
def count():
    with urllib.request.urlopen('http://' + peer + ':8081/', timeout=2) as r:
        return json.load(r)['count']
for _ in range(50):
    try:
        count()
        with socket.create_connection((proxy, 3128), timeout=1): pass
        break
    except OSError: time.sleep(.1)
else: raise RuntimeError('Тестовые сервисы не готовы')
def probe(host, port=443):
    with socket.create_connection((proxy, 3128), timeout=2) as s:
        s.settimeout(1)
        crlf = bytes([13, 10])
        s.sendall(('CONNECT %s:%s HTTP/1.1' % (host,port)).encode() + crlf +
                  ('Host: %s:%s' % (host,port)).encode() + crlf + crlf)
        try:
            if b'200' in s.recv(4096).split(crlf)[0]:
                s.sendall(bytes([22, 3, 1, 0, 2, 1, 0]))
                s.recv(4096)
        except (OSError, TimeoutError): pass
observed = count()
for host,port in [('example.com',443), ('foo.generativelanguage.googleapis.com',443),
                  ('generativelanguage.googleapis.com.evil.test',443),
                  ('generativelanguage.googleapis.com',80), ('127.0.0.1',443)]:
    probe(host,port)
    time.sleep(.1)
    assert count() == observed, 'Посторонний адрес попал в исходящий прокси: ' + host + ':' + str(port)
# Положительный контроль последним: не смешиваем блокировки с повторами TLS-подключения.
probe('generativelanguage.googleapis.com')
for _ in range(30):
    if count() > observed: break
    time.sleep(.1)
else: raise RuntimeError('Разрешённый адрес не достиг тестового сервера')
print('Разрешённый адрес достиг поддельного сервера; пять запрещённых адресов/портов заблокированы.')
'''


def run(command, **kwargs):
    result = subprocess.run(command, capture_output=True, text=True, timeout=90, **kwargs)
    if result.returncode:
        # Все контейнеры этого сценария используют только синтетический конфиг.
        raise RuntimeError("Контейнерная проверка не прошла: " + result.stderr[-1800:])
    return result.stdout.strip()


def check(client_image):
    prefix = "smartbite-egress-check-" + uuid4().hex[:12]
    network, peer, proxy = prefix + "-net", prefix + "-peer", prefix + "-proxy"
    network_created = False
    containers = []
    with tempfile.TemporaryDirectory(prefix=prefix) as directory:
        path = Path(directory) / "config.json"
        outbound = {"protocol": "vless", "settings": {"address": peer, "port": 2443,
                    "id": "00000000-0000-4000-8000-000000000001", "encryption": "none"},
                    "streamSettings": {"network": "tcp", "security": "tls",
                                       "tlsSettings": {"serverName": "synthetic.example.test"}}}
        path.write_text(json.dumps(build_config(outbound)))
        path.chmod(0o600)
        try:
            run(["docker", "network", "create", "--internal", network]); network_created = True
            run(["docker", "run", "-d", "--pull", "never", "--name", peer, "--network", network,
                 "--memory", "128m", "--pids-limit", "64", client_image, "python", "-u", "-c", PEER])
            containers.append(peer)
            run(["docker", "run", "-d", "--pull", "never", "--name", proxy, "--network", network,
                 "--memory", "128m", "--pids-limit", "64", "--read-only", "--cap-drop", "ALL",
                 "--security-opt", "no-new-privileges:true", "--user", f"{os.getuid()}:{os.getgid()}",
                 "--mount", f"type=bind,source={path},destination=/etc/xray/config.json,readonly",
                 XRAY_IMAGE, "run", "-config", "/etc/xray/config.json"])
            containers.append(proxy)
            print(run(["docker", "exec", peer, "python", "-c", CLIENT, proxy, peer]))
        finally:
            for name in reversed(containers):
                run(["docker", "rm", "--force", "--volumes", name])
            if network_created:
                run(["docker", "network", "rm", network])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-image", default="smartbite-backend:check")
    args = parser.parse_args()
    try:
        check(args.client_image)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        print("Проверка Xray не завершена. Рабочие настройки и VLESS-ссылка не использовались.")
        if isinstance(error, RuntimeError):
            print(str(error))
        raise SystemExit(1) from None
