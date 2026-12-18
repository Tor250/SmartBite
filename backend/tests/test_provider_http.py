import pytest
from app.provider_http import proxy_opener
from app.gemini_adapter import create_client


@pytest.mark.parametrize("value", ["socks5://host:1234", "http://", "http://host:0", "http://host:65536", "http://host/path", "http://host?key=private", "http://host/#private", "http://host:bad"])
def test_invalid_proxy_does_not_expose_configuration(value):
    with pytest.raises(ValueError) as error:
        proxy_opener(value)
    assert value not in str(error.value)


@pytest.mark.parametrize("url", ["http://proxy.example.test:3128", "https://proxy.example.test:443"])
def test_proxy_is_scoped_to_gemini_and_survives_review_schema(monkeypatch, url):
    captured = []
    class Opener:
        def open(self, *_args, **_kwargs):
            return None
    monkeypatch.setattr("app.provider_http.build_opener", lambda handler: captured.append(handler.proxies) or Opener())
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
    monkeypatch.setenv("SMARTBITE_GEMINI_PROXY_URL", url)
    client = create_client()
    assert captured == [{"https": url}]
    assert client.for_schema({"type": "object"})._opener == client._opener
