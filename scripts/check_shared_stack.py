"""Конечный HTTP smoke для изолированного demo API, без браузера, модели и почты.

Запуск оператором: python3 scripts/check_shared_stack.py --api-url http://127.0.0.1:18080
Два синтетических токена передаются JSON через stdin: author_token и recipient_token.
Сценарий меняет только переданные тестовые аккаунты. Автоматического повтора и
очистки после ошибки нет: при неизвестном исходе оператор сначала проверяет стек.
Первая сохранённая и оценённая копия остаётся для проверки технических метрик.
"""

import argparse
import json
import re
import signal
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

TOTAL_SECONDS = 90
REQUEST_SECONDS = 8
MAX_BODY = 512_000
PUBLIC_FIELDS = {
    "title", "ingredients", "steps", "preparation_time_minutes",
    "missing_products", "warning", "estimated_difficulty",
}
PRIVATE_REVIEW = "Синтетический личный отзыв автора, не для общей ссылки"
PRIVATE_CONTEXT = "Синтетическое личное пожелание автора"


class SmokeFailure(Exception):
    def __init__(self, stage, status=0):
        self.stage, self.status = stage, status
        super().__init__(stage)


class SafeParser(argparse.ArgumentParser):
    def error(self, _message):
        raise SmokeFailure("cli")


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, _request, _file, _code, _message, _headers, _url):
        return None


def loopback_origin(value):
    """Разрешён только явный HTTP origin; возвращённые сервером URL не открываются."""
    try:
        parts = urlsplit(value)
        if (
            value != value.strip() or any(ord(char) <= 32 for char in value)
            or parts.scheme != "http" or parts.hostname not in {"localhost", "127.0.0.1"}
            or parts.username is not None or parts.password is not None
            or parts.path not in {"", "/"} or parts.query or parts.fragment
            or (parts.port is not None and not 1 <= parts.port <= 65535)
        ):
            raise ValueError
        return f"http://{parts.hostname}" + (f":{parts.port}" if parts.port is not None else "")
    except (TypeError, ValueError):
        raise SmokeFailure("loopback_guard") from None


def read_credentials(stream):
    raw = stream.read(8193)
    if len(raw) > 8192:
        raise SmokeFailure("stdin_guard")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        raise SmokeFailure("stdin_guard") from None
    if not isinstance(value, dict) or set(value) != {"author_token", "recipient_token"}:
        raise SmokeFailure("stdin_guard")
    tokens = [value["author_token"], value["recipient_token"]]
    if any(not isinstance(token, str) or not 1 <= len(token) <= 4096
           or any(ord(char) <= 32 or ord(char) >= 127 for char in token) for token in tokens):
        raise SmokeFailure("stdin_guard")
    if tokens[0] == tokens[1]:
        raise SmokeFailure("distinct_accounts_guard")
    return tokens


class Client:
    def __init__(self, origin, deadline):
        self.origin = loopback_origin(origin)
        self.deadline = deadline
        # Не используем proxy из окружения и не переносим Authorization через redirect.
        self.opener = build_opener(ProxyHandler({}), NoRedirects())
        self.demo_ready = False
        self.stage, self.status = "health_demo", 0
        self.completed = []

    def need(self, condition):
        if not condition:
            raise SmokeFailure(self.stage, self.status)

    def done(self):
        self.completed.append(self.stage)

    def call(self, stage, path, *, token=None, method="GET", payload=None, key=None, expected=200):
        self.stage, self.status = stage, 0
        if not path.startswith("/api/") or "?" in path or "#" in path:
            raise SmokeFailure("path_guard")
        if method != "GET" and not self.demo_ready:
            raise SmokeFailure("demo_guard")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise SmokeFailure("deadline")
        headers = {"Accept": "application/json", "X-Request-ID": str(uuid4())}
        if token:
            headers["Authorization"] = "Bearer " + token
        if key:
            headers["Idempotency-Key"] = key
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(self.origin + path, data=body, headers=headers, method=method)
        try:
            try:
                response = self.opener.open(request, timeout=min(REQUEST_SECONDS, remaining))
            except HTTPError as error:
                response = error
            with response:
                self.status = response.status
                response_headers = response.headers
                raw = response.read(MAX_BODY + 1)
            if time.monotonic() >= self.deadline:
                raise SmokeFailure("deadline")
            if len(raw) > MAX_BODY:
                raise SmokeFailure(stage, self.status)
            if self.status != expected:
                raise SmokeFailure(stage, self.status)
            value = json.loads(raw) if raw else None
            return value, response_headers
        except SmokeFailure:
            raise
        except Exception:
            # Ни URL, ни строка исключения, ни тело ответа не попадают в отчёт.
            raise SmokeFailure(stage, self.status) from None

    def object(self, stage, path, **kwargs):
        value, _headers = self.call(stage, path, **kwargs)
        self.need(isinstance(value, dict))
        return value

    def library_ids(self, stage, token):
        value, _headers = self.call(stage, "/api/recipes", token=token)
        self.need(isinstance(value, list))
        ids = [row.get("id") for row in value if isinstance(row, dict)]
        self.need(len(ids) == len(value) and all(type(item) is int and item > 0 for item in ids))
        self.need(len(set(ids)) == len(ids))
        return set(ids)


def recipe_id(client, value):
    identity = value.get("id")
    client.need(type(identity) is int and identity > 0)
    return identity


def clean_profile(allergies=None):
    return {
        "provider": "default", "preferences": [], "exclusions": [], "allergies": allergies or [],
        "conditions": [], "medications": [], "use_preferences": False,
        "learn_from_feedback": False, "save_history": True,
        "ai_review_enabled": False, "share_health_context": False,
    }


def run(client, author, recipient):
    health, headers = client.call("health_demo", "/api/health")
    client.need(health == {"status": "ok"} and headers.get("X-SmartBite-Generator") == "demo")
    client.demo_ready = True
    client.done()

    author_profile = client.object("author_profile", "/api/profile", token=author)
    client.need(isinstance(author_profile.get("email"), str) and bool(author_profile["email"]))
    client.done()
    recipient_profile = client.object("recipient_profile", "/api/profile", token=recipient)
    client.need(isinstance(recipient_profile.get("email"), str) and bool(recipient_profile["email"]))
    client.need(author_profile["email"] != recipient_profile["email"])
    client.done()

    for stage, token in [("prepare_author_demo", author), ("prepare_recipient_demo", recipient)]:
        profile = client.object(stage, "/api/profile", token=token, method="PUT", payload=clean_profile())
        client.need(profile.get("provider") == "default" and profile.get("ai_review_enabled") is False
                    and profile.get("share_health_context") is False and profile.get("save_history") is True)
        client.done()
    baseline = client.library_ids("recipient_baseline", recipient)
    client.done()

    original = client.object("author_generate_demo", "/api/recipes/generate", token=author, method="POST",
        payload={"mode": "from_products", "products": ["рис"], "provider": "default",
                 "ai_review_enabled": False, "request_context": PRIVATE_CONTEXT})
    original_id = recipe_id(client, original)
    client.need(original.get("generator") == "demo"
                and any("рис" in row.get("name", "").lower() for row in original.get("ingredients", [])))
    client.done()
    original_path = f"/api/recipes/{original_id}"
    value = client.object("author_save", original_path + "/save", token=author, method="PUT", payload={})
    client.need(value.get("is_saved") is True)
    client.done()
    value = client.object("author_rating_one", original_path + "/rating", token=author, method="PUT",
        payload={"taste_score": 1, "clarity_score": 1, "liked": False, "review": PRIVATE_REVIEW})
    client.need(value.get("taste_score") == 1 and value.get("review") == PRIVATE_REVIEW)
    client.done()
    sharing = client.object("author_share", original_path + "/share", token=author, method="POST", payload={})
    try:
        shared_url = urlsplit(sharing["share_url"])
        match = re.fullmatch(r"/api/shared/recipes/([A-Za-z0-9_-]{1,256})", shared_url.path)
        client.need(match is not None and not shared_url.query and not shared_url.fragment)
        shared_path = "/api/shared/recipes/" + quote(match[1], safe="")
    except (KeyError, TypeError, ValueError):
        raise SmokeFailure(client.stage, client.status) from None
    client.done()

    public = client.object("public_dto_privacy", shared_path)
    client.need(set(public) == PUBLIC_FIELDS)
    client.need(isinstance(public["ingredients"], list) and isinstance(public["steps"], list))
    client.need(all(isinstance(row, dict) and set(row) <= {"name", "quantity"} for row in public["ingredients"]))
    client.need(all(isinstance(row, dict) and set(row) <= {"instruction", "duration_minutes"} for row in public["steps"]))
    serialized = json.dumps(public, ensure_ascii=False)
    client.need(all(secret not in serialized for secret in
        [PRIVATE_REVIEW, PRIVATE_CONTEXT, author_profile["email"], recipient_profile["email"], author, recipient]))
    client.done()

    first_key = str(uuid4())
    first = client.object("recipient_import", shared_path + "/import", token=recipient, method="POST",
                          payload={}, key=first_key, expected=201)
    first_id = recipe_id(client, first)
    client.need(first_id != original_id and first.get("is_saved") is True and first.get("mode") == "preferences")
    client.need(all(first.get(field) is None for field in (
        "parent_recipe_id", "request_context", "personal_difficulty", "taste_score", "clarity_score",
        "review", "liked", "kcal_per_serving", "nutrition_servings")))
    client.need(all(first.get(field) == [] for field in (
        "input_products", "request_preferences", "request_exclusions", "equipment")))
    client.need(first.get("estimated_difficulty") == public["estimated_difficulty"])
    client.need(first.get("missing_products") == [row["name"] for row in first.get("ingredients", [])])
    client.need(PRIVATE_REVIEW not in json.dumps(first, ensure_ascii=False)
                and PRIVATE_CONTEXT not in json.dumps(first, ensure_ascii=False))
    client.done()
    replay = client.object("recipient_same_uuid_replay", shared_path + "/import", token=recipient, method="POST",
                           payload={}, key=first_key, expected=201)
    client.need(recipe_id(client, replay) == first_id)
    client.done()
    current_ids = client.library_ids("recipient_no_duplicate", recipient)
    client.need(current_ids == baseline | {first_id})
    client.done()

    first_path = f"/api/recipes/{first_id}"
    value = client.object("recipient_rating_five", first_path + "/rating", token=recipient, method="PUT",
        payload={"taste_score": 5, "clarity_score": 5, "liked": True, "review": "Синтетический отзыв получателя"})
    client.need(value.get("taste_score") == 5 and value.get("clarity_score") == 5)
    client.done()
    value = client.object("independent_author_rating", original_path, token=author)
    client.need(value.get("taste_score") == 1 and value.get("review") == PRIVATE_REVIEW)
    client.done()
    client.call("author_cannot_read_copy", first_path, token=author, expected=404)
    client.done()
    client.call("recipient_cannot_read_original", original_path, token=recipient, expected=404)
    client.done()

    profile = client.object("recipient_rice_allergy", "/api/profile", token=recipient, method="PUT",
                            payload=clean_profile(["рис"]))
    client.need(profile.get("allergies") == ["рис"])
    client.done()
    client.call("recipient_allergy_blocks_import", shared_path + "/import", token=recipient, method="POST",
                payload={}, key=str(uuid4()), expected=422)
    client.done()
    client.need(client.library_ids("allergy_created_no_copy", recipient) == current_ids)
    client.done()
    profile = client.object("recipient_reset_allergy", "/api/profile", token=recipient, method="PUT",
                            payload=clean_profile())
    client.need(profile.get("allergies") == [])
    client.done()
    second_key = str(uuid4())
    second = client.object("second_copy_for_tombstone", shared_path + "/import", token=recipient, method="POST",
                           payload={}, key=second_key, expected=201)
    second_id = recipe_id(client, second)
    client.need(second_id not in {first_id, original_id})
    client.done()

    client.call("author_revoke", original_path + "/share", token=author, method="DELETE", expected=204)
    client.done()
    client.call("revoked_public_link", shared_path, expected=404)
    client.done()
    client.call("revoked_new_import", shared_path + "/import", token=recipient, method="POST",
                payload={}, key=str(uuid4()), expected=404)
    client.done()
    value = client.object("revoked_original_key_replay", shared_path + "/import", token=recipient, method="POST",
                          payload={}, key=first_key, expected=201)
    client.need(recipe_id(client, value) == first_id and value.get("taste_score") == 5)
    client.done()
    client.call("delete_original", original_path, token=author, method="DELETE", expected=204)
    client.done()
    value = client.object("copy_survives_original_deletion", first_path, token=recipient)
    client.need(recipe_id(client, value) == first_id and value.get("is_saved") is True and value.get("taste_score") == 5)
    client.done()
    client.call("delete_second_copy", f"/api/recipes/{second_id}", token=recipient, method="DELETE", expected=204)
    client.done()
    value = client.object("deleted_key_tombstone", shared_path + "/import", token=recipient, method="POST",
                          payload={}, key=second_key, expected=409)
    detail = value.get("detail")
    client.need(isinstance(detail, dict) and detail.get("code") == "IMPORT_DELETED")
    client.done()
    client.need(client.library_ids("rated_copy_remains_for_metrics", recipient) == baseline | {first_id})
    client.done()


def main(argv=None):
    client = None
    completed = []
    previous_handler = None

    def expired(_signum, _frame):
        raise SmokeFailure("deadline")

    try:
        started = time.monotonic()
        previous_handler = signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, TOTAL_SECONDS)
        parser = SafeParser(description=__doc__)
        parser.add_argument("--api-url", required=True)
        args = parser.parse_args(argv)
        origin = loopback_origin(args.api_url)
        author, recipient = read_credentials(sys.stdin.buffer)
        client = Client(origin, started + TOTAL_SECONDS)
        completed = client.completed
        run(client, author, recipient)
        report = {"status": "PASS", "passed": len(completed), "stages": completed}
        result = 0
    except SmokeFailure as error:
        report = {"status": "FAIL", "stage": error.stage, "http_status": error.status,
                  "passed": len(completed), "stages": completed}
        result = 1
    except (Exception, KeyboardInterrupt):
        report = {"status": "FAIL", "stage": client.stage if client else "setup",
                  "http_status": client.status if client else 0,
                  "passed": len(completed), "stages": completed}
        result = 1
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        if previous_handler is not None:
            signal.signal(signal.SIGALRM, previous_handler)
    print(json.dumps(report, ensure_ascii=False))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
