"""Модель книги через API: воспроизводимые перестановки переходов и независимый реестр.

Воспроизведение одного варианта оператором из backend:
python -m pytest -q -o addopts= tests/test_library_state_machine.py -k seed_7

В отличие от фиксированных journeys следующий допустимый переход выбирается по
seed. Ожидаемые владелец, история, избранное и оценки меняются только командами
модели. ORM, строки БД и прикладные функции не используются для oracle.
"""

from dataclasses import dataclass
from random import Random
from urllib.parse import urlsplit
from uuid import UUID

import pytest

from app import main
from app.generator import DemoRecipeGenerator
from test_api import auth, register


SEEDS = (7, 22, 61)
MAX_HTTP_CALLS = 100
PREREQUISITES = {
    "generate_source": set(),
    "generate_other": set(),
    "save_source": {"generate_source"},
    "rate_source": {"generate_source"},
    "share_source": {"generate_source"},
    "import_unknown_ack": {"share_source", "rate_source"},
    "unsave_copy": {"import_unknown_ack"},
    "rate_copy": {"import_unknown_ack"},
    "revoke_source": {"import_unknown_ack"},
    "delete_source": {"revoke_source", "save_source", "rate_source"},
    "retry_import": {"delete_source", "unsave_copy", "rate_copy"},
    "save_copy": {"retry_import"},
}


@dataclass
class ExpectedRecipe:
    owner: int
    created_order: int
    saved: bool = False
    taste: int | None = None
    clarity: int | None = None
    liked: bool | None = None
    review: str | None = None


class LostImportAcknowledgement(ConnectionError):
    """Сервер уже ответил, но подтверждение не дошло до пользовательского сценария."""


class CountedApi:
    """Общий конечный бюджет, включая регистрацию, проверки и запрещённые действия."""

    def __init__(self, client, seed, trace):
        self.client, self.seed, self.trace = client, seed, trace
        self.mailbox = client.mailbox
        self.calls = 0

    def request(self, method, path, **kwargs):
        assert self.calls < MAX_HTTP_CALLS, (self.seed, self.trace, "HTTP budget")
        self.calls += 1
        return self.client.request(method, path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)


class LibraryMachine:
    def __init__(self, client, seed):
        self.seed = seed
        self.random = Random(seed)
        self.trace = []
        self.api = CountedApi(client, seed, self.trace)
        self.headers = [
            auth(register(self.api, f"model-{seed}-{owner}@example.test")["access_token"])
            for owner in range(2)
        ]
        self.source_owner = seed % 2
        self.recipient = 1 - self.source_owner
        self.records = {}
        self.aliases = {}
        self.created = 0
        self.done = set()
        self.share_path = None
        self.revoked = False
        self.import_key = str(UUID(int=self.random.getrandbits(128), version=4))

    @property
    def context(self):
        return f"seed={self.seed}; transitions={','.join(self.trace)}"

    def call(self, owner, method, path, *, status=200, payload=None, key=None, params=None):
        headers = dict(self.headers[owner]) if owner is not None else {}
        if key is not None:
            headers["Idempotency-Key"] = key
        options = {"headers": headers}
        if payload is not None:
            options["json"] = payload
        if params is not None:
            options["params"] = params
        response = self.api.request(method, path, **options)
        assert response.status_code == status, (self.context, method, status, response.status_code)
        return response

    def add(self, response, owner, *, saved=False):
        # ID — непрозрачный результат команды; состояние не заимствуется из ответа.
        recipe_id = response.json()["id"]
        assert type(recipe_id) is int and recipe_id > 0, self.context
        assert recipe_id not in self.records, self.context
        self.created += 1
        self.records[recipe_id] = ExpectedRecipe(owner, self.created, saved=saved)
        return recipe_id

    def path(self, alias):
        return f"/api/recipes/{self.aliases[alias]}"

    def generate(self, alias, owner):
        response = self.call(owner, "POST", "/api/recipes/generate", payload={
            "mode": "from_products", "products": ["рис", "томат"],
            "provider": "default", "ai_review_enabled": False,
        })
        assert response.json()["generator"] == "demo", self.context
        self.aliases[alias] = self.add(response, owner)

    def favorite(self, alias, saved):
        recipe_id = self.aliases[alias]
        expected = self.records[recipe_id]
        self.call(expected.owner, "PUT" if saved else "DELETE", self.path(alias) + "/save")
        expected.saved = saved

    def rate(self, alias, score):
        expected = self.records[self.aliases[alias]]
        review = f"Синтетический отзыв роли {expected.owner}, оценка {score}"
        payload = {"taste_score": score, "clarity_score": score,
                   "liked": score >= 3, "review": review}
        self.call(expected.owner, "PUT", self.path(alias) + "/rating", payload=payload)
        expected.taste = expected.clarity = score
        expected.liked, expected.review = score >= 3, review

    def import_without_ack(self):
        response = self.call(self.recipient, "POST", self.share_path + "/import",
                             status=201, payload={}, key=self.import_key)
        # Только тестовый наблюдатель запоминает выданный ID для независимого реестра.
        # Пользовательский повтор ниже не использует ни ID, ни тело потерянного ответа.
        self.aliases["copy"] = self.add(response, self.recipient, saved=True)
        raise LostImportAcknowledgement("Синтетическая потеря подтверждения после записи")

    def legal(self, action):
        source = self.records.get(self.aliases.get("source"))
        copy = self.records.get(self.aliases.get("copy"))
        conditions = {
            "generate_source": "source" not in self.aliases,
            "generate_other": "other" not in self.aliases,
            "save_source": source is not None and not source.saved,
            "rate_source": source is not None and source.taste is None,
            "share_source": source is not None and self.share_path is None,
            "import_unknown_ack": source is not None and self.share_path is not None and not self.revoked,
            "unsave_copy": copy is not None and copy.saved,
            "rate_copy": copy is not None and copy.taste is None,
            "revoke_source": source is not None and self.share_path is not None and not self.revoked,
            "delete_source": source is not None and copy is not None and self.revoked,
            "retry_import": source is None and copy is not None and not copy.saved and copy.taste == 5,
            "save_copy": copy is not None and not copy.saved,
        }
        return conditions[action]

    def transition(self, action):
        self.trace.append(action)
        if action == "generate_source":
            self.generate("source", self.source_owner)
        elif action == "generate_other":
            self.generate("other", self.recipient)
        elif action == "save_source":
            self.favorite("source", True)
        elif action == "rate_source":
            self.rate("source", 1)
        elif action == "share_source":
            response = self.call(self.source_owner, "POST", self.path("source") + "/share")
            self.share_path = urlsplit(response.json()["share_url"]).path
            assert self.share_path.startswith("/api/shared/recipes/"), self.context
        elif action == "import_unknown_ack":
            with pytest.raises(LostImportAcknowledgement):
                self.import_without_ack()
        elif action == "unsave_copy":
            self.favorite("copy", False)
        elif action == "rate_copy":
            self.rate("copy", 5)
        elif action == "revoke_source":
            self.call(self.source_owner, "DELETE", self.path("source") + "/share", status=204)
            self.revoked = True
            self.call(None, "GET", self.share_path, status=404)
        elif action == "delete_source":
            self.call(self.source_owner, "DELETE", self.path("source"), status=204)
            del self.records[self.aliases["source"]]
            self.call(self.source_owner, "GET", self.path("source"), status=404)
        elif action == "retry_import":
            response = self.call(self.recipient, "POST", self.share_path + "/import",
                                 status=201, payload={}, key=self.import_key)
            assert response.json()["id"] == self.aliases["copy"], self.context
            self.assert_row(response.json(), self.aliases["copy"])
        elif action == "save_copy":
            self.favorite("copy", True)
        else:
            raise AssertionError((self.context, "Неизвестный переход"))
        self.done.add(action)
        self.assert_invariants()

    def expected_ids(self, owner, kind):
        records = [(recipe_id, record) for recipe_id, record in self.records.items()
                   if record.owner == owner and (kind == "history" or record.saved)]
        return [recipe_id for recipe_id, _record in
                sorted(records, key=lambda item: item[1].created_order, reverse=True)]

    def assert_row(self, row, recipe_id):
        expected = self.records[recipe_id]
        assert row["id"] == recipe_id, self.context
        assert row["is_saved"] is expected.saved, self.context
        assert row["taste_score"] == expected.taste, self.context
        assert row["clarity_score"] == expected.clarity, self.context
        assert row["liked"] is expected.liked, self.context
        assert row["review"] == expected.review, self.context

    def assert_page(self, owner, kind, page=1):
        expected = self.expected_ids(owner, kind)
        response = self.call(owner, "GET", "/api/recipes/page", params={
            "kind": kind, "page": page, "page_size": 1,
        })
        value = response.json()
        assert value["total"] == len(expected), self.context
        assert value["pages"] == max(1, len(expected)), self.context
        assert value["page"] == page and value["page_size"] == 1, self.context
        assert [row["id"] for row in value["items"]] == expected[page - 1:page], self.context
        for row in value["items"]:
            assert self.records[row["id"]].owner == owner, self.context
            self.assert_row(row, row["id"])

    def probe_foreign_owner(self):
        if not self.records:
            return
        candidates = sorted(self.records, key=lambda recipe_id: self.records[recipe_id].created_order)
        recipe_id = candidates[(self.seed + len(self.done)) % len(candidates)]
        expected = self.records[recipe_id]
        probes = (
            ("GET", "", None),
            ("PUT", "/save", None),
            ("DELETE", "/save", None),
            ("PUT", "/rating", {"taste_score": 3}),
            ("POST", "/share", None),
            ("DELETE", "/share", None),
            ("DELETE", "", None),
        )
        method, suffix, payload = probes[len(self.done) % len(probes)]
        self.call(1 - expected.owner, method, f"/api/recipes/{recipe_id}" + suffix,
                  payload=payload, status=404)

    def assert_invariants(self):
        # Сначала запрещённая попытка, затем проверка, что она не изменила обе книги.
        self.probe_foreign_owner()
        collections = [(owner, kind) for owner in range(2) for kind in ("history", "saved")]
        for owner, kind in collections:
            self.assert_page(owner, kind)
        # При двух записях проверяем вторую страницу, иначе — пустую устаревшую.
        owner, kind = max(collections, key=lambda pair: len(self.expected_ids(*pair)))
        expected = self.expected_ids(owner, kind)
        self.assert_page(owner, kind, page=len(expected) if len(expected) > 1 else 2)

    def run(self):
        self.assert_invariants()
        while len(self.done) < len(PREREQUISITES):
            available = sorted(action for action, parents in PREREQUISITES.items()
                               if action not in self.done and parents <= self.done and self.legal(action))
            assert available, (self.context, "Нет допустимого перехода")
            self.transition(self.random.choice(available))
        copy = self.records[self.aliases["copy"]]
        assert copy.owner == self.recipient and copy.saved and copy.taste == 5, self.context
        assert self.aliases["source"] not in self.records, self.context
        assert self.api.calls <= MAX_HTTP_CALLS, self.context


@pytest.mark.parametrize("seed", SEEDS, ids=lambda seed: f"seed_{seed}")
def test_library_state_machine_matches_independent_ledger(api_client, monkeypatch, seed):
    # Fixture api_client использует поддельную почту; поставщик здесь строго локальный.
    monkeypatch.setattr(main, "generator", DemoRecipeGenerator())
    monkeypatch.setattr(main, "reviewer", None)
    machine = LibraryMachine(api_client, seed)
    machine.run()
