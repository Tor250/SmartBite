import json
from types import SimpleNamespace
import pytest
from sqlalchemy import func, select
from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, RecipeSafetyCheckError, generate_recipe
from app.generator import DemoRecipeGenerator
from app.models import Recipe, UsageEvent
from app.personalization import personal_context
from app.recipe_review import JsonRecipeReviewer
from test_api import auth, register


def command(**values):
    return GenerateRecipeCommand(mode="from_products", products=["рис"], description=None, preferences=[], exclusions=[], **values)


class JsonClient:
    def __init__(self, value):
        self.value, self.inputs = value, []
    def request_json(self, system_instruction, input_json):
        self.inputs.append(json.loads(input_json))
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


@pytest.mark.parametrize("value", ["[]", "{}", "bad-json", '{"verdict":"approved"}', '{"verdict":"x","message":"ok"}', '{"verdict":"approved","message":""}', '{"verdict":"approved","message":1}', 'x' * 4001, RuntimeError("private detail")])
def test_extra_review_fails_closed(value):
    with pytest.raises(RecipeSafetyCheckError):
        generate_recipe(command(ai_review_enabled=True), DemoRecipeGenerator(), JsonRecipeReviewer(JsonClient(value)))


@pytest.mark.parametrize("verdict", ["rejected", "uncertain"])
def test_extra_review_rejection_is_not_a_recipe(verdict):
    client = JsonClient(json.dumps(dict(verdict=verdict, message="Уточните способ приготовления.")))
    with pytest.raises(RecipeRequestError, match="не подтвердила"):
        generate_recipe(command(ai_review_enabled=True), DemoRecipeGenerator(), JsonRecipeReviewer(client))


def test_review_runs_after_deterministic_gate_and_only_when_enabled():
    client = JsonClient('{"verdict":"approved","message":"Явных противоречий не найдено."}')
    reviewer = JsonRecipeReviewer(client)
    assert generate_recipe(command(), DemoRecipeGenerator(), reviewer).review_status == "not_requested"
    assert client.inputs == []
    assert generate_recipe(command(ai_review_enabled=True, health_context=["Синтетический контекст"]), DemoRecipeGenerator(), reviewer).review_status == "passed"
    assert client.inputs[0]["health_context"] == ["Синтетический контекст"]
    with pytest.raises(RecipeRequestError):
        generate_recipe(GenerateRecipeCommand("from_products", ["рис"], None, [], ["рис"], ai_review_enabled=True), DemoRecipeGenerator(), reviewer)
    assert len(client.inputs) == 1
    with pytest.raises(RecipeSafetyCheckError, match="не настроена"):
        generate_recipe(command(ai_review_enabled=True), DemoRecipeGenerator())


def test_personalization_flags_do_not_disable_exclusions():
    profile = SimpleNamespace(preferences=["итальянская кухня"], exclusions=["рис"], allergies=["молоко"], conditions=["синтетическая запись"], medications=["тестовый препарат"], use_preferences=False, learn_from_feedback=False, share_health_context=False)
    value = personal_context(profile, ["прошлая оценка"], allow_health_context=True)
    assert value.preferences == [] and value.health_context == [] and value.exclusions == ["рис", "молоко"]
    profile.use_preferences = profile.learn_from_feedback = profile.share_health_context = True
    value = personal_context(profile, ["прошлая оценка"], allow_health_context=True)
    assert value.preferences == ["итальянская кухня", "прошлая оценка"] and len(value.health_context) == 2
    assert personal_context(None, []).exclusions == []


def test_profile_partial_settings_and_health_privacy(api_client):
    headers = auth(register(api_client)["access_token"])
    values = dict(preferences=["острое"], allergies=["молоко"], conditions=["синтетическая запись"], medications=["тестовый препарат"], collect_statistics=False)
    assert api_client.put("/api/profile", headers=headers, json=values).status_code == 200
    api_client.put("/api/profile", headers=headers, json={"save_history": False})
    after = api_client.get("/api/profile", headers=headers).json()
    assert after["allergies"] == ["молоко"] and after["preferences"] == ["острое"]
    assert "collect_statistics" not in after
    assert after["save_history"] is False and after["share_health_context"] is False
    assert api_client.put("/api/profile", headers=headers, json={"medications": ["x" * 101]}).status_code == 422


def test_pagination_search_and_owner_isolation(api_client, db_session):
    first, second = register(api_client, "first@example.test"), register(api_client, "second@example.test")
    records = [Recipe(user_id=first["user_id"], mode="from_products", title=f"Рецепт {i:02}", is_saved=i % 2 == 0, ingredients=[dict(name="томат" if i % 2 == 0 else "рис", quantity=None)]) for i in range(25)]
    db_session.add_all(records + [Recipe(user_id=second["user_id"], mode="from_products", title="Чужой")]); db_session.commit()
    headers = auth(first["access_token"])
    one = api_client.get("/api/recipes/page?page_size=10", headers=headers).json()
    two = api_client.get("/api/recipes/page?page_size=10&page=2", headers=headers).json()
    assert one["total"] == 25 and one["pages"] == 3 and len(two["items"]) == 10
    assert not {item["id"] for item in one["items"]} & {item["id"] for item in two["items"]}
    assert api_client.get("/api/recipes/page?kind=saved&q=ТОМАТ&page_size=5", headers=headers).json()["total"] == 13
    assert api_client.get("/api/recipes/page?q=%25", headers=headers).json()["total"] == 0
    assert api_client.get("/api/recipes/page?page=999", headers=headers).json()["items"] == []
    assert api_client.get("/api/recipes/page?page_size=51", headers=headers).status_code == 422
    assert api_client.get("/api/recipes/page?page=0", headers=headers).status_code == 422
    assert api_client.get(f'/api/recipes/{records[0].id}', headers=auth(second["access_token"])).status_code == 404


def test_history_opt_out_and_explicit_save(api_client, db_session):
    headers = auth(register(api_client)["access_token"])
    api_client.put("/api/profile", headers=headers, json={"save_history": False, "collect_statistics": False})
    response = api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]})
    assert response.status_code == 200 and response.json()["id"] is None
    assert db_session.scalar(select(func.count(Recipe.id))) == db_session.scalar(select(func.count(UsageEvent.id))) == 0
    recipe = {key: response.json()[key] for key in ("title", "ingredients", "steps", "preparation_time_minutes", "missing_products")}
    body = {"source": {"products": ["рис"]}, "recipe": recipe}
    saved = api_client.post("/api/recipes/import", headers=headers, json=body)
    assert saved.status_code == 201 and saved.json()["is_saved"] is True
    recipe_id = saved.json()["id"]
    assert api_client.get(f"/api/recipes/{recipe_id}", headers=headers).status_code == 200
    assert api_client.delete(f"/api/recipes/{recipe_id}/save", headers=headers).json()["is_saved"] is False
    assert api_client.delete("/api/recipes/99999/save", headers=headers).status_code == 404
    api_client.put("/api/profile", headers=headers, json={"allergies": ["рис"]})
    assert api_client.post("/api/recipes/import", headers=headers, json=body).status_code == 422


def test_personalization_consent_and_optional_review(api_client, monkeypatch):
    headers = auth(register(api_client)["access_token"])
    class CapturingGenerator(DemoRecipeGenerator):
        seen = []
        def generate(self, mode, products, preferences, description):
            self.seen.append(preferences)
            return super().generate(mode, products, preferences, description)
    generator = CapturingGenerator(); monkeypatch.setattr(main, "generator", generator)
    api_client.put("/api/profile", headers=headers, json={"preferences": ["острое"], "use_preferences": False, "ai_review_enabled": True})
    monkeypatch.setattr(main, "reviewer", None)
    assert api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]}).status_code == 503
    response = api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"], "preferences": ["разовое"], "ai_review_enabled": False})
    assert response.status_code == 200 and generator.seen[-1] == ["разовое"]
    recipe_id = response.json()["id"]
    rated = api_client.put(f"/api/recipes/{recipe_id}/rating", headers=headers, json={"taste_score": 4, "clarity_score": 5})
    assert rated.status_code == 200 and rated.json()["taste_score"] == 4
    for value in (6, True):
        assert api_client.put(f"/api/recipes/{recipe_id}/rating", headers=headers, json={"taste_score": value}).status_code == 422


def test_legacy_statistics_setting_keeps_general_aggregates_and_admin_boundary(api_client, db_session, monkeypatch):
    headers = auth(register(api_client, "stats@example.test")["access_token"])
    monkeypatch.setenv("SMARTBITE_ADMIN_EMAILS", "stats@example.test")
    response = api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]})
    api_client.put(f'/api/recipes/{response.json()["id"]}/rating', headers=headers, json={"liked": True})
    changed = api_client.put("/api/profile", headers=headers, json={"collect_statistics": False})
    assert changed.status_code == 200 and "collect_statistics" not in changed.json()
    summary = api_client.get("/api/admin/analytics", headers=headers).json()
    assert summary["users_total"] == summary["recipes_total"] == summary["ratings_total"] == 1
    assert summary["popular_recipes"] == []
    before = db_session.scalar(select(func.count(UsageEvent.id)))
    api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]})
    assert db_session.scalar(select(func.count(UsageEvent.id))) == before
    guest = api_client.post("/api/v1/recipes/generate", json={"mode": "from_products", "products": ["рис"]})
    assert guest.status_code == 200
    assert api_client.get("/api/admin/analytics", headers=headers).json()["recipes_total"] == 3
    current = api_client.get("/api/admin/operations?period=today&timezone=UTC", headers=headers)
    assert current.status_code == 200 and current.json()["totals"]["requests"] == 3


@pytest.mark.parametrize("provider", ["gemini", "qwen"])
def test_review_uses_separate_provider_schema(provider):
    from app.gemini_adapter import GeminiRecipeJsonClient
    from app.qwen_adapter import QwenRecipeJsonClient
    from app.recipe_review import REVIEW_RESPONSE_SCHEMA
    captured = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self, _limit):
            value = '{"verdict":"approved","message":"Проверено."}'
            return json.dumps({"candidates": [{"content": {"parts": [{"text": value}]}}]} if provider == "gemini" else {"choices": [{"message": {"content": value}}]}).encode()
    def opener(request, **_kwargs):
        captured.append(json.loads(request.data)); return Response()
    client = GeminiRecipeJsonClient("test-key", "test-model", opener) if provider == "gemini" else QwenRecipeJsonClient("test-key", "test-model", opener=opener)
    generate_recipe(command(ai_review_enabled=True), DemoRecipeGenerator(), JsonRecipeReviewer(client))
    body = captured[0]
    schema = body["generationConfig"]["responseFormat"]["text"]["schema"] if provider == "gemini" else body["response_format"]["json_schema"]["schema"]
    assert schema == REVIEW_RESPONSE_SCHEMA


@pytest.mark.parametrize("password", ["12345", "1234567890123456", "Password-12345", "aaaaaaaaa1", "abcabcabcabc", "толькобуквы", "qwerty123456", "abcdef1234"])
def test_weak_new_password_is_rejected(password):
    from app.auth_service import validate_password
    with pytest.raises(ValueError):
        validate_password(password)


@pytest.mark.parametrize("password", ["strong-pass-123", "четыре разных слова для пароля", "парк-река-ветер-2026"])
def test_long_passwords_and_phrases_are_allowed(password):
    from app.auth_service import validate_password
    validate_password(password)


def test_login_by_code_is_one_time_and_does_not_change_password(api_client):
    account = register(api_client); headers = auth(account["access_token"])
    body = {"email": "cook@example.org"}
    assert api_client.post("/api/auth/login/code/request", json=body).status_code == 202
    code = api_client.mailbox.messages[-1][2]
    assert api_client.mailbox.messages[-1][1].value == "login"
    assert api_client.post("/api/auth/login/code/request", json=body).status_code == 429
    assert api_client.post("/api/auth/password/reset", json={**body, "code": code, "password": "new-strong-pass-123"}).status_code == 400
    result = api_client.post("/api/auth/login/code/verify", json={**body, "code": code})
    assert result.status_code == 200 and result.json()["access_token"]
    assert api_client.get("/api/profile", headers=auth(result.json()["access_token"])).status_code == 200
    assert api_client.post("/api/auth/login/code/verify", json={**body, "code": code}).status_code == 400
    assert api_client.post("/api/auth/login", json={**body, "password": "strong-pass-123"}).status_code == 200
    assert api_client.post("/api/auth/login/code/request", json={"email": "unknown@example.test"}).status_code == 202
    assert api_client.post("/api/auth/login/code/verify", json={"email": "unknown@example.test", "code": "123456"}).status_code == 400


def test_feedback_scores_are_bounded_context_and_can_be_disabled(api_client, monkeypatch):
    headers = auth(register(api_client)["access_token"])
    class CapturingGenerator(DemoRecipeGenerator):
        seen = []
        def generate(self, mode, products, preferences, description):
            self.seen.append(preferences)
            return super().generate(mode, products, preferences, description)
    value = CapturingGenerator(); monkeypatch.setattr(main, "generator", value)
    first = api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]}).json()
    api_client.put(f'/api/recipes/{first["id"]}/rating', headers=headers, json={"taste_score": 5, "clarity_score": 1})
    api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]})
    assert any("понравились" in text for text in value.seen[-1])
    assert any("непонятны" in text for text in value.seen[-1])
    api_client.put("/api/profile", headers=headers, json={"learn_from_feedback": False})
    api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]})
    assert value.seen[-1] == []


def test_extra_review_and_refinement_do_not_persist_when_history_disabled(api_client, db_session, monkeypatch):
    monkeypatch.setenv("SMARTBITE_ALLOW_HEALTH_CONTEXT", "true")
    headers = auth(register(api_client)["access_token"])
    api_client.put("/api/profile", headers=headers, json={"ai_review_enabled": True, "save_history": False, "share_health_context": True, "conditions": ["синтетический контекст"], "medications": ["тестовая запись"]})
    client = JsonClient('{"verdict":"approved","message":"Проверено."}')
    monkeypatch.setattr(main, "reviewer", JsonRecipeReviewer(client))
    response = api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]})
    assert response.status_code == 200 and response.json()["review_status"] == "passed"
    assert len(client.inputs[-1]["health_context"]) == 2
    source = {"mode": "from_products", "products": ["рис"], "ai_review_enabled": False}
    recipe = {key: response.json()[key] for key in ("title", "ingredients", "steps", "preparation_time_minutes", "missing_products")}
    refined = api_client.post("/api/recipes/refine-transient", headers=headers, json={"source": source, "recipe": recipe, "scope": "replace", "instruction": "Другой вариант"})
    assert refined.status_code == 200 and refined.json()["review_status"] == "passed"
    assert db_session.scalar(select(func.count(Recipe.id))) == 0
    api_client.put("/api/profile", headers=headers, json={"share_health_context": False})
    api_client.post("/api/recipes/generate", headers=headers, json={"mode": "from_products", "products": ["рис"]})
    assert client.inputs[-1]["health_context"] == []


def test_drink_restrictions_do_not_make_inventory_products_interchangeable():
    from app.safety import check_ingredients, contains_excluded_name, canonical_name
    assert check_ingredients(["рис", "морковь"], ["алкоголь", "зверобой"]).allowed
    assert not check_ingredients(["вино"], ["алкоголь"]).allowed
    assert contains_excluded_name("Влейте немного белого вина.", ["алкоголь"])
    assert canonical_name("вино") != canonical_name("водка")
    assert not check_ingredients(["йогурт"], ["молоко"]).allowed


def test_provider_choices_do_not_expose_keys_and_reject_unconfigured(api_client, monkeypatch):
    from app.providers import select_provider, ProviderUnavailable
    monkeypatch.delenv("GEMINI_API_KEY", raising=False); monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    values = api_client.get("/api/generation/options").json()
    assert values == [{"id": "default", "name": "По настройкам сервера", "available": True}, {"id": "gemini", "name": "Gemini", "available": False}, {"id": "qwen", "name": "Qwen", "available": False}]
    with pytest.raises(ProviderUnavailable): select_provider("gemini", DemoRecipeGenerator())
    assert api_client.post("/api/v1/recipes/generate", json={"products": ["рис"], "provider": "qwen"}).status_code == 422
    account = register(api_client); headers = auth(account["access_token"])
    assert api_client.put("/api/profile", headers=headers, json={"provider": "qwen"}).status_code == 422
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-not-a-real-key")
    assert select_provider("gemini", None).client is not None
    assert "synthetic-not-a-real-key" not in api_client.get("/api/generation/options").text
    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic-not-a-real-key")
    assert select_provider("qwen", None).client is not None
    options = api_client.get("/api/cooking/options").json()
    assert any("Силиконовый коврик" in option["name"] for option in options)
    assert any(option["category"] == "Выпечка" for option in options)


def test_server_blocks_health_transfer_even_if_profile_flag_was_saved(api_client, monkeypatch):
    monkeypatch.delenv("SMARTBITE_ALLOW_HEALTH_CONTEXT", raising=False)
    headers = auth(register(api_client)["access_token"])
    monkeypatch.delenv("SMARTBITE_PHOTO_INPUT", raising=False)
    assert api_client.get("/api/generation/capabilities").json() == {
        "health_context_available": False, "photo_input_available": False, "photo_label_available": False,
    }
    assert api_client.put("/api/profile", headers=headers, json={"share_health_context": True}).status_code == 422
    profile = SimpleNamespace(preferences=[], exclusions=[], allergies=[], conditions=["синтетическая запись"], medications=[], use_preferences=True, learn_from_feedback=True, share_health_context=True)
    assert personal_context(profile, []).health_context == []
    monkeypatch.setenv("SMARTBITE_ALLOW_HEALTH_CONTEXT", "true")
    assert api_client.get("/api/generation/capabilities").json()["health_context_available"] is True
