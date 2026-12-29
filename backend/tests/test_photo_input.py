"""Только искусственные пиксели и поставщик. Внешней сети нет."""
import base64
import io
import json
import struct
import zlib
from urllib.error import HTTPError

import pytest

from app import main, photo_api
from app.application.photo_products import MAX_BYTES, SCHEMA, photo_png, photo_products
from app.gemini_adapter import GeminiRecipeJsonClient
from app.generation_runner import GenerationBusy, GenerationTimedOut


URL = "/api/products/photo"
PIXELS = b"\x00\x02\x00\x01\xff\x00\x00\x00\xff\x00"
BINARY = {"Content-Type": "application/octet-stream"}


def test_png_rebuilt_from_rgb_without_metadata():
    data = photo_png(PIXELS)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    chunks = []
    rest = data[8:]
    while rest:
        size, kind = struct.unpack_from(">I4s", rest)
        value = rest[8:8+size]
        assert zlib.crc32(kind + value) == struct.unpack_from(">I", rest, 8+size)[0]
        chunks.append((kind, value))
        rest = rest[12+size:]
    assert [key for key, _ in chunks] == [b"IHDR", b"IDAT", b"IEND"]
    assert struct.unpack_from(">II", chunks[0][1]) == (2, 1)
    assert zlib.decompress(chunks[1][1]) == b"\0" + PIXELS[4:]


def envelope(data):
    return io.BytesIO(json.dumps({"candidates": [{
        "finishReason": "STOP", "content": {"parts": [{"text": json.dumps(data)}]},
    }]}).encode())


def test_single_multimodal_request_without_identity_or_context():
    calls = []

    def send(request, timeout):
        assert 0 < timeout <= 25
        calls.append(json.loads(request.data))
        return envelope({"products": ["Овсяные хлопья", "свёкла", "СВЕКЛА"]})

    client = GeminiRecipeJsonClient("synthetic", "test", send)
    assert photo_products(PIXELS, client) == ["Овсяные хлопья", "свёкла"]
    req, = calls
    assert set(req) == {"contents", "systemInstruction", "generationConfig"}
    assert req["generationConfig"]["responseFormat"]["text"]["schema"] == SCHEMA
    text, image = req["contents"][0]["parts"]
    assert text == {"text": "Назови видимые продукты."}
    assert image == {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(photo_png(PIXELS)).decode()}}


@pytest.mark.parametrize("data", [
    [], {"products": ["хлеб"], "prompt": "other"}, {"products": False}, {"products": ["рис"] * 25},
    {"products": [1]}, {"products": [""]}, {"products": ["а" * 65]}, {"products": ["рис\nпродукт"]},
    {"products": ["<script>"]}, {"products": ["1 кг"]}, {"products": ["https://example.test/"]},
])
def test_discards_bad_answers_as_a_whole(data):
    client = GeminiRecipeJsonClient("", "test", lambda *a, **k: envelope(data))
    with pytest.raises(ValueError):
        photo_products(PIXELS, client)


@pytest.fixture
def access(api_client, monkeypatch):
    email = "photo@example.test"
    credentials = {"email": email, "password": "synthetic-password-for-photo"}
    assert api_client.post("/api/auth/register", json=credentials).status_code == 201
    result = api_client.post("/api/auth/email/verify", json={**credentials, "code": api_client.mailbox.messages[-1][2]})
    assert result.status_code == 200
    monkeypatch.setattr(photo_api, "quota", photo_api.PhotoQuota())
    monkeypatch.setattr(photo_api, "create_client", lambda: pytest.fail("Недопустимый вызов поставщика"))
    monkeypatch.setattr(photo_api, "available", lambda: True)
    return {**BINARY, "Authorization": "Bearer " + result.json()["access_token"]}


def test_capability_is_opt_in(monkeypatch, api_client):
    def flag():
        return api_client.get("/api/generation/capabilities").json()["photo_input_available"]
    values = {}
    monkeypatch.setattr(photo_api, "getenv", lambda key, default="": values.get(key, default))
    assert not flag()
    values["SMARTBITE_PHOTO_INPUT"] = "true"
    assert not flag()
    values["GEMINI_API_KEY"] = "test"
    assert flag()
    del values["SMARTBITE_PHOTO_INPUT"]
    assert not flag()


def test_no_guest_or_disabled_upload(api_client, access, monkeypatch):
    assert api_client.post(URL, headers=BINARY, content=PIXELS).status_code == 401
    monkeypatch.setattr(photo_api, "available", lambda: False)
    assert api_client.post(URL, headers=access, content=PIXELS).status_code == 404


def test_rejects_bad_frames_before_quota(api_client, access):
    for body in [b"", b"\x00\x00\x00\x01", b"\x02\x01\0\1" + 513 * b"abc", PIXELS[:-1], PIXELS+b"extra"]:
        assert api_client.post(URL, headers=access, content=body).status_code == 422
    for extra in [{"Content-Type": "image/png"}, {"Content-Encoding": "gzip"}]:
        assert api_client.post(URL, headers={**access, **extra}, content=PIXELS).status_code == 415
    assert api_client.post(URL, headers=access, content=b"x"*(MAX_BYTES+1)).status_code == 413
    assert not photo_api.quota._recent


def test_limits_stream_even_without_length():
    import asyncio
    from fastapi import HTTPException, Request
    frames = iter([bytes(MAX_BYTES), b"!"])

    async def receive():
        return {"type": "http.request", "body": next(frames), "more_body": True}

    request = Request({"type": "http", "headers": [(b"content-type", b"application/octet-stream")]}, receive)
    with pytest.raises(HTTPException) as error:
        asyncio.run(photo_api._read(request))
    assert error.value.status_code == 413


def test_no_history_no_profile_no_auto_generation_and_no_caching(api_client, access, monkeypatch):
    calls = []

    def send(request, timeout):
        calls.append(request.data)
        return envelope({"products": ["рис"] if len(calls) == 1 else []})

    monkeypatch.setattr(photo_api, "create_client", lambda: GeminiRecipeJsonClient("", "test", send))
    for want in [["рис"], [], []]:
        response = api_client.post(URL, headers=access, content=PIXELS)
        assert response.json() == {"products": want}
        assert response.headers["cache-control"] == "no-store"
    assert api_client.post(URL, headers=access, content=PIXELS).status_code == 429
    assert len(calls) == 3 and all(b"photo@example.test" not in b for b in calls)
    assert api_client.get("/api/recipes/history", headers=access).json() == []


def test_global_budget_expires(monkeypatch):
    t = 0
    monkeypatch.setattr(photo_api, "monotonic", lambda: t)
    quota = photo_api.PhotoQuota()
    assert all(quota.take(i) for i in range(24))
    assert not quota.take(99)
    t = 600
    assert quota.take(99)


def test_no_retry_or_diagnostics_containing_image(api_client, access, monkeypatch, caplog):
    calls = []

    def fail(request, timeout):
        calls.append(True)
        raise HTTPError("https://example.test", 503, "RAW_PROVIDER_ERROR", {}, io.BytesIO())

    monkeypatch.setattr(photo_api, "create_client", lambda: GeminiRecipeJsonClient("", "test", fail))
    result = api_client.post(URL, headers=access, content=PIXELS)
    assert result.status_code == 503 and len(calls) == 1
    for sensitive in ["RAW_PROVIDER_ERROR", base64.b64encode(photo_png(PIXELS)).decode(), "photo@example.test"]:
        assert sensitive not in caplog.text + result.text


@pytest.mark.parametrize("error, status", [(GenerationBusy, 429), (GenerationTimedOut, 504)])
def test_existing_runner_failures_are_closed(api_client, access, monkeypatch, error, status):
    async def stop(*args):
        raise error()
    monkeypatch.setattr(main.generation_runner, "run", stop)
    assert api_client.post(URL, headers=access, content=PIXELS).status_code == status


LABEL_URL = "/api/nutrition/label-photo"
FACTS = {"basis": "100g", "kcal": "123", "protein": "16.5", "fat": "5", "carbs": "3,2"}


def test_pack_gate_requires_both_flags_and_session(api_client, access, monkeypatch):
    monkeypatch.delenv("SMARTBITE_PHOTO_LABEL", raising=False)
    assert not api_client.get("/api/generation/capabilities").json()["photo_label_available"]
    assert api_client.post(LABEL_URL, headers=access, content=PIXELS).status_code == 404
    monkeypatch.setenv("SMARTBITE_PHOTO_LABEL", "true")
    assert api_client.get("/api/generation/capabilities").json()["photo_label_available"]
    assert api_client.post(LABEL_URL, headers=BINARY, content=PIXELS).status_code == 401
    assert api_client.post(LABEL_URL, headers=access, content=PIXELS[:-1]).status_code == 422
    monkeypatch.setattr(photo_api, "available", lambda: False)
    assert api_client.post(LABEL_URL, headers=access, content=PIXELS).status_code == 404
    assert not photo_api.quota._recent


def test_photo_label_output_no_write_shared_limit(api_client, access, monkeypatch):
    from app.application.photo_label import SCHEMA as LABEL_SCHEMA

    monkeypatch.setenv("SMARTBITE_PHOTO_LABEL", "true")
    calls = []

    def send(request, timeout):
        data = json.loads(request.data)
        calls.append(data)
        if len(calls) == 1:
            return envelope({"products": ["рис"]})
        if len(calls) == 2:
            return envelope({**FACTS, "carbs": "", "fat": "0"})
        return envelope(dict.fromkeys(FACTS, ""))

    monkeypatch.setattr(photo_api, "create_client", lambda: GeminiRecipeJsonClient("", "test", send))
    assert api_client.post(URL, headers=access, content=PIXELS).status_code == 200
    response = api_client.post(LABEL_URL, headers=access, content=PIXELS)
    assert response.json() == {"facts": {"kcal": "123", "protein": "16,5", "fat": "0", "carbs": ""}}
    assert response.headers["cache-control"] == "no-store"
    assert api_client.post(LABEL_URL, headers=access, content=PIXELS).json() == {"facts": None}
    assert api_client.post(LABEL_URL, headers=access, content=PIXELS).status_code == 429
    assert len(calls) == 3
    assert calls[1]["generationConfig"]["responseFormat"]["text"]["schema"] == LABEL_SCHEMA
    text, image = calls[1]["contents"][0]["parts"]
    assert text == {"text": "Перепиши значения КБЖУ с упаковки."}
    assert image == {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(photo_png(PIXELS)).decode()}}
    assert "photo@example.test" not in json.dumps(calls)
    assert api_client.get("/api/recipes/history", headers=access).json() == []


@pytest.mark.parametrize("changes", [
    {"basis": "100ml"}, {"basis": "portion"}, {"basis": ""}, {"carbs": "3 г"},
    {"kcal": "1001"}, {"kcal": "123 кДж"}, {"kcal": "1e2"}, {"fat": None},
    {"fat": "0,0001"}, {"protein": False}, {"fat": "-5"}, {"fat": "90"},
    {"name": "PRIVATE_NAME"}, {"protein": "менее 1"},
])
def test_bad_pack_never_passes_to_client(api_client, access, monkeypatch, changes):
    monkeypatch.setenv("SMARTBITE_PHOTO_LABEL", "true")
    monkeypatch.setattr(photo_api, "create_client", lambda: GeminiRecipeJsonClient(
        "", "test", lambda *a, **k: envelope({**FACTS, **changes}),
    ))
    response = api_client.post(LABEL_URL, headers=access, content=PIXELS)
    assert response.status_code == 503
    assert "PRIVATE_NAME" not in response.text and "123" not in response.text


def test_discard_repeated_keys_and_missing_values():
    from app.application.photo_label import read_pack

    class Fake:
        def request_photo_json(self, *args, **kwargs):
            return self.raw

    client = Fake()
    for client.raw in ['{"basis":"100g"}', '[]', json.dumps(FACTS)[:-1] + ', "fat":"2"}']:
        with pytest.raises(ValueError):
            read_pack(PIXELS, client)
