import importlib.util
from pathlib import Path

import pytest


@pytest.mark.parametrize("mode", ["ai", None])
def test_stack_check_refuses_real_or_unknown_generator_before_recipe_requests(monkeypatch, mode):
    path = Path(__file__).resolve().parents[2] / "scripts" / "check_running_stack.py"
    spec = importlib.util.spec_from_file_location("smartbite_stack_check_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    requests = []

    def request(url, **kwargs):
        requests.append((url, kwargs))
        headers = {"X-Request-ID": "smartbite-docker-check", "Cache-Control": "no-store"}
        if mode is not None:
            headers["X-SmartBite-Generator"] = mode
        return 200, headers, '{"status":"ok"}'

    monkeypatch.setattr(module, "request", request)
    with pytest.raises(AssertionError, match="демонстрационным генератором"):
        module.check("http://api.example.test", "http://web.example.test")
    assert requests == [("http://api.example.test/api/health", {})]
