"""Свободный ввод разбирается вместе с рецептом, без отдельного обращения к модели."""
import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.database import engine
from app.generator import DemoRecipeGenerator, RecipeRefusedError, StructuredRecipeGenerator
from app.models import Profile, Recipe, User


def payload(source=None, names=None, **changes):
    names = names or ["рис", "томат"]
    result = {
        "status": "recipe", "title": "Ужин",
        "preparation_time_minutes": 20, "estimated_difficulty": 2,
        "source_products": ["риса", "помидоры"] if source is None else source,
        "ingredients": [{"name": name, "quantity": "100 г"} for name in names],
        "steps": [{"instruction": "Приготовьте указанные продукты в кастрюле на плите 20 минут.",
                   "duration_minutes": 20}],
        "missing_products": [],
    }
    result.update(changes)
    return result


class Provider:
    def __init__(self, response=None):
        self.response = payload() if response is None else response
        self.calls = []

    def request_json(self, instruction, source):
        self.calls.append((instruction, json.loads(source)))
        return json.dumps(self.response, ensure_ascii=False)


def command(**changes):
    values = {
        "mode": "from_products", "products": [], "products_text": "У меня 100 г риса и помидоры",
        "description": "Ужин", "preferences": ["без жарки"], "exclusions": [],
    }
    values.update(changes)
    return GenerateRecipeCommand(**values)


def authenticated(client):
    email = "text-input@example.test"
    password = "synthetic-password-123"
    assert client.post("/api/auth/register", json={"email": email, "password": password}).status_code == 201
    result = client.post("/api/auth/email/verify", json={
        "email": email, "password": password, "code": client.mailbox.messages[-1][2],
    })
    assert result.status_code == 200
    return {"Authorization": f"Bearer {result.json()['access_token']}"}


def test_raw_products_are_forwarded_once_with_recipe_conditions():
    provider = Provider()
    request = command(equipment=["Плита"], request_context="На одного", exclusions=["молоко"])
    result = generate_recipe(request, StructuredRecipeGenerator(provider))
    assert len(provider.calls) == 1
    instruction, sent = provider.calls[0]
    assert sent["products"] == []
    assert sent["products_text"] == request.products_text
    assert sent["preferences"] == ["без жарки"]
    assert "На одного" in sent["description"] and "Плита" in sent["description"]
    assert "из source_products" in instruction
    assert "каждый ингредиент, кроме обычной воды, должен присутствовать в source_products" in instruction
    assert "каждый ингредиент, кроме обычной воды, должен присутствовать в products." not in instruction
    assert result.input_products == ["риса", "помидоры"]
    assert [item.name for item in result.ingredients] == ["рис", "томат"]


def test_raw_inventory_accepts_plain_water_without_changing_user_products():
    provider = Provider(payload(steps=[{"instruction": "Залейте кипятком."}]))
    result = generate_recipe(command(exclusions=["молоко"]), StructuredRecipeGenerator(provider))

    assert len(provider.calls) == 1
    assert result.input_products == ["риса", "помидоры"]
    assert [item.name for item in result.ingredients] == ["рис", "томат", "вода"]
    assert result.ingredients[-1].quantity is None
    assert result.missing_products == []


def test_raw_input_has_no_pre_generation_dictionary_barrier():
    provider = Provider(payload(source=["особый соус"], names=["особый соус"]))
    result = generate_recipe(command(products_text="У меня особый соус"), StructuredRecipeGenerator(provider))
    assert len(provider.calls) == 1
    assert result.input_products == ["особый соус"]


def test_reviewed_spellings_work_with_literal_source_and_exclusions():
    provider = Provider(payload(source=["куриной грудки", "белого риса"], names=["куриное филе", "рис"]))
    result = generate_recipe(command(products_text="300 г куриной грудки 100 г белого риса",
                                     exclusions=["молоко"]), StructuredRecipeGenerator(provider))
    assert result.input_products == ["куриной грудки", "белого риса"]


@pytest.mark.parametrize("source", [[], None, ["рис", "оливковое масло"], ["курица"]])
def test_model_cannot_invent_the_parsed_inventory(source):
    response = payload(source=["рис"], names=["рис"])
    response["source_products"] = source
    provider = Provider(response)
    with pytest.raises(RecipeRequestError, match="подтвердить"):
        generate_recipe(command(products_text="рис"), StructuredRecipeGenerator(provider))
    assert len(provider.calls) == 1


@pytest.mark.parametrize("response,exclusions,message", [
    (payload(source=["рис"], names=["рис", "томат"]), [], "нет в вашем списке"),
    (payload(source=["рис", "молоко"], names=["рис", "молоко"]), ["молоко"], "пищевое исключение"),
    (payload(source=["рис"], names=["рис"],
             steps=[{"instruction": "Добавьте молоко.", "duration_minutes": 1}]), ["молоко"], "исключения"),
    (payload(source=["особый соус"], names=["особый соус"]), ["молоко"], "Не удалось проверить «особый соус»"),
])
def test_raw_flow_preserves_inventory_and_exclusion_checks(response, exclusions, message):
    provider = Provider(response)
    with pytest.raises(RecipeRequestError, match=message):
        generate_recipe(command(products_text="рис молоко особый соус", exclusions=exclusions),
                        StructuredRecipeGenerator(provider))
    assert len(provider.calls) == 1


def test_preferences_raw_inventory_still_derives_products_to_buy():
    provider = Provider(payload(source=["риса"], names=["рис", "томат"]))
    result = generate_recipe(command(mode="preferences"), StructuredRecipeGenerator(provider))
    assert result.input_products == ["риса"]
    assert result.missing_products == ["томат"]


def test_ambiguous_demo_text_is_a_refusal_instead_of_an_unhandled_error():
    with pytest.raises(RecipeRefusedError):
        DemoRecipeGenerator().generate_from_text("from_products", "абракадабра абракадабра", [], None)


@pytest.mark.parametrize("endpoint", ["/api/v1/recipes/generate", "/api/v1/mvp/recipes/generate"])
def test_both_guest_entry_points_accept_text_and_return_validated_inventory(api_client, monkeypatch, endpoint):
    provider = Provider()
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    result = api_client.post(endpoint, json={"products_text": "У меня 100 г риса и помидоры",
                                             "exclusions": ["молоко"]})
    assert result.status_code == 200, result.text
    assert result.json()["input_products"] == ["риса", "помидоры"]
    assert len(provider.calls) == 1


@pytest.mark.parametrize("body", [
    {"products_text": "рис", "products": ["томат"]},
    {"products_text": "x" * 4001},
    {"products_text": " \n "},
])
def test_invalid_source_request_is_rejected_before_provider(api_client, monkeypatch, body):
    provider = Provider()
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    assert api_client.post("/api/v1/recipes/generate", json=body).status_code == 422
    assert provider.calls == []


def test_failed_raw_interpretation_returns_no_recipe(api_client, monkeypatch):
    provider = Provider(payload(source=["рис", "оливковое масло"], names=["рис"]))
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    result = api_client.post("/api/v1/recipes/generate", json={"products_text": "рис"})
    assert result.status_code == 422
    assert result.json()["code"] == "RECIPE_REJECTED"
    assert "title" not in result.json()
    assert len(provider.calls) == 1


@pytest.mark.parametrize("signed_in", [False, True])
@pytest.mark.parametrize("raw_source", [False, True])
def test_guest_and_transient_refinement_keep_the_interpreted_inventory(api_client, monkeypatch, signed_in, raw_source):
    headers = authenticated(api_client) if signed_in else {}
    if signed_in:
        assert api_client.put("/api/profile", headers=headers, json={"save_history": False}).status_code == 200
    provider = Provider()
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    endpoint = "/api/recipes/generate" if signed_in else "/api/v1/recipes/generate"
    generated = api_client.post(endpoint, headers=headers,
                                json={"mode": "from_products", "products_text": "У меня 100 г риса и помидоры"})
    assert generated.status_code == 200, generated.text
    recipe = generated.json()
    refined = api_client.post("/api/recipes/refine-transient" if signed_in else "/api/v1/recipes/refine",
                              headers=headers, json={
        "scope": "clarify", "instruction": "Подробнее про приготовление.",
        "source": {**({"products_text": "У меня 100 г риса и помидоры"} if raw_source else {"products": recipe["input_products"]}),
                   "exclusions": ["молоко"]},
        "recipe": {key: recipe[key] for key in ["title", "ingredients", "steps", "preparation_time_minutes", "missing_products"]},
    })
    assert refined.status_code == 200, refined.text
    assert refined.json()["input_products"] == ["риса", "помидоры"]
    assert len(provider.calls) == 2
    if raw_source:
        assert provider.calls[1][1]["products_text"] == "У меня 100 г риса и помидоры"
    else:
        assert provider.calls[1][1]["products"] == ["риса", "помидоры"]
        assert "products_text" not in provider.calls[1][1]


def test_account_history_persists_interpreted_products_and_honours_profile(api_client, monkeypatch):
    headers = authenticated(api_client)
    assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["молоко"]}).status_code == 200
    provider = Provider()
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    result = api_client.post("/api/recipes/generate", headers=headers,
                             json={"mode": "from_products", "products_text": "У меня 100 г риса и помидоры"})
    assert result.status_code == 200, result.text
    stored = api_client.get(f"/api/recipes/{result.json()['id']}", headers=headers)
    assert stored.status_code == 200
    assert stored.json()["input_products"] == ["риса", "помидоры"]
    history = api_client.get("/api/recipes/history", headers=headers)
    assert history.status_code == 200
    assert history.json()[0]["input_products"] == ["риса", "помидоры"]
    provider.response = payload(source=["молоко"], names=["молоко"])
    refused = api_client.post("/api/recipes/generate", headers=headers,
                              json={"mode": "from_products", "products_text": "молоко"})
    assert refused.status_code == 422
    assert len(provider.calls) == 2


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")
def test_parsed_products_round_trip_postgres_in_a_new_session():
    candidate = generate_recipe(command(), StructuredRecipeGenerator(Provider()))
    user_id = None
    with Session(engine) as session:
        try:
            user = User(email=f"source-{uuid4().hex}@example.test", password_salt="synthetic",
                        password_hash="synthetic", profile=Profile())
            session.add(user)
            session.flush()
            user_id = user.id
            recipe = Recipe(user_id=user.id, mode="from_products", input_products=candidate.input_products,
                            title=candidate.title, ingredients=[{"name": i.name, "quantity": i.quantity} for i in candidate.ingredients],
                            steps=[{"instruction": s.instruction, "duration_minutes": s.duration_minutes} for s in candidate.steps],
                            missing_products=[], is_saved=False)
            session.add(recipe)
            session.commit()
            recipe_id = recipe.id
            with Session(engine) as reader:
                stored = reader.get(Recipe, recipe_id)
                assert stored.input_products == ["риса", "помидоры"]
                assert [item["name"] for item in stored.ingredients] == ["рис", "томат"]
        finally:
            session.rollback()
            if user_id is not None:
                user = session.get(User, user_id)
                if user is not None:
                    session.delete(user)
                    session.commit()


@pytest.mark.parametrize("account", [True, False])
def test_meal_constraints_before_showing_and_recording(api_client, monkeypatch, account):
    headers = authenticated(api_client) if account else {}
    endpoint = "/api/recipes/generate" if account else "/api/v1/recipes/generate"
    provider = Provider(payload(names=["рис"]))
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    body = {"mode": "from_products", "products_text": "риса, помидоры", "use_first": ["помидоры"], "max_minutes": 20}
    refused = api_client.post(endpoint, headers=headers, json=body)
    assert refused.status_code == 422
    assert "не все выбранные" in refused.text.lower()
    assert len(provider.calls) == 1
    assert "помидоры" in provider.calls[0][1]["description"]
    assert "20" in provider.calls[0][1]["description"]
    if account:
        assert api_client.get("/api/recipes/history", headers=headers).json() == []
    provider.response = payload()
    response = api_client.post(endpoint, headers=headers, json=body)
    assert response.status_code == 200
    assert response.json()["preparation_time_minutes"] == 20


@pytest.mark.parametrize("changes", [
    {"preparation_time_minutes": None},
    {"preparation_time_minutes": 21},
    {"steps": [{"instruction": "Готовьте на плите.", "duration_minutes": 21}]},
])
def test_time_must_be_known_and_fit(changes):
    with pytest.raises(RecipeRequestError, match="время"):
        generate_recipe(command(max_minutes=20), StructuredRecipeGenerator(Provider(payload(**changes))))


@pytest.mark.parametrize("changes", [
    {"use_first": ("огурцы",)}, {"use_first": ("вода",)},
    {"use_first": ("помидоры",), "exclusions": ["томат"]},
    {"use_first": ("рис",), "mode": "preferences"},
    {"max_minutes": True}, {"max_minutes": 0},
])
def test_bad_limit_or_priority_rejected_before_provider(changes):
    provider = Provider()
    with pytest.raises(RecipeRequestError):
        generate_recipe(command(**changes), StructuredRecipeGenerator(provider))
    assert not provider.calls


def test_oat_products_must_not_cover_each_other():
    names = ["овсяные хлопья", "овсяная мука"]
    provider = Provider(payload(source=names, names=[names[1]]))
    with pytest.raises(RecipeRequestError, match="Не все выбранные"):
        generate_recipe(command(products_text=", ".join(names), use_first=(names[0],)), StructuredRecipeGenerator(provider))


def _budget(maximum=9990):
    return {"max_kopecks": maximum, "offers": [{"name": "рис", "unit": "г", "size": 400, "price_kopecks": 9990}]}


@pytest.mark.parametrize("account", [True, False])
def test_limit_checked_before_account_history_and_presentation(api_client, monkeypatch, account):
    headers = authenticated(api_client) if account else {}
    endpoint = "/api/recipes/generate" if account else "/api/v1/recipes/generate"
    provider = Provider(payload(source=[], names=["рис"]))
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    body = {"mode": "preferences", "description": "Ужин", "purchase_budget": _budget(9989)}
    refused = api_client.post(endpoint, headers=headers, json=body)
    assert refused.status_code == 422 and "превышает" in refused.text.lower()
    if account:
        assert api_client.get("/api/recipes/history", headers=headers).json() == []
    body["purchase_budget"] = _budget()
    accepted = api_client.post(endpoint, headers=headers, json=body)
    assert accepted.status_code == 200, accepted.text
    recipe = accepted.json()
    assert recipe["purchase_kopecks"] == 9990
    assert recipe["missing_products"] == ["рис"]
    assert len(provider.calls) == 2
    assert "9990" in provider.calls[-1][1]["description"]
    if account:
        stored = api_client.get(f"/api/recipes/{recipe['id']}", headers=headers).json()
        assert stored.get("purchase_kopecks") is None
        assert "9990" not in json.dumps(stored, ensure_ascii=False)


@pytest.mark.parametrize("patch", [
    {"max_kopecks": 0}, {"max_kopecks": True}, {"offers": []}, {"offers": [{"price_kopecks": 1}]},
    {"offers": [{**_budget()["offers"][0], "size": "30"}]}, {"offers": _budget()["offers"] * 2},
    {"offers": [{**_budget()["offers"][0], "unit": "кг"}]}, {"offers": [{**_budget()["offers"][0], "price_kopecks": -1}]},
])
def test_invalid_quote_not_sent(api_client, monkeypatch, patch):
    provider = Provider()
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    response = api_client.post("/api/v1/recipes/generate", json={
        "mode": "preferences", "description": "Ужин", "purchase_budget": {**_budget(), **patch},
    })
    assert response.status_code == 422
    assert not provider.calls


def test_home_products_not_billed_and_missing_price_not_assumed_free():
    from app.application.purchase_budget import Budget, Offer

    budget = Budget(9990, (Offer("рис", 400, "г", 9990),))
    req = command(mode="preferences", products=["томат"], products_text=None, purchase_budget=budget)
    meal = generate_recipe(req, StructuredRecipeGenerator(Provider(payload(source=["томат"]))))
    assert meal.purchase_kopecks == 9990
    assert meal.missing_products == ["рис"]
    with pytest.raises(RecipeRequestError, match="без цены"):
        generate_recipe(req, StructuredRecipeGenerator(Provider(payload(source=["томат"], names=["гречка"]))))
    with pytest.raises(RecipeRequestError, match="По настроению"):
        generate_recipe(command(purchase_budget=budget), StructuredRecipeGenerator(Provider()))


def test_budget_does_not_override_exclusions():
    from app.application.purchase_budget import Budget, Offer

    req = command(mode="preferences", products_text=None, exclusions=["рис"],
                  purchase_budget=Budget(1000, (Offer("рис", 400, "г", 100),)))
    with pytest.raises(RecipeRequestError) as caught:
        generate_recipe(req, StructuredRecipeGenerator(Provider(payload(source=[], names=["рис"]))))
    assert "лимит" not in str(caught.value)
