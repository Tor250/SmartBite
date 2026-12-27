import pytest
from sqlalchemy import func, select

from app import main
from app.application.recipes import RecipeSafetyCheckError
from app.generation_runner import GenerationBusy, GenerationTimedOut
from app.generator import RecipeDraft, RecipeGenerationError, RecipeIngredient, RecipeRefusedError, RecipeStep
from app.models import Recipe, RecipeRequestSetting
from test_api import auth, register


class CapturingGenerator:
    def __init__(self):
        self.ingredients = [RecipeIngredient("рис", "100 г")]
        self.calls = []

    def generate(self, mode, products, preferences, description):
        self.calls.append((mode, products, preferences, description))
        return RecipeDraft("Рис", self.ingredients, 20, [RecipeStep("Сварите рис в кастрюле.", 20)], [])


def anonymous_request():
    return {
        "scope": "clarify", "instruction": "Уточни, сколько воды нужно для варки",
        "source": {"mode": "from_products", "products": ["рис"], "preferences": ["без жарки"]},
        "recipe": {
            "title": "Рис", "ingredients": [{"name": "рис", "quantity": "100 г"}],
            "steps": [{"instruction": "Сварите рис в кастрюле.", "duration_minutes": 20}],
            "preparation_time_minutes": 20,
        },
    }


def test_anonymous_refinement_passes_original_context_without_saving_history(api_client, db_session, monkeypatch):
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    response = api_client.post("/api/v1/recipes/refine", json=anonymous_request())

    assert response.status_code == 200
    assert response.json()["mode"] == "from_products"
    assert generator.calls[0][0:3] == ("from_products", ["рис"], ["без жарки"])
    assert '"quantity": "100 г"' in generator.calls[0][3]
    assert db_session.scalar(select(func.count(Recipe.id))) == 0
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]


def test_anonymous_refinement_respects_one_time_exclusions(api_client, monkeypatch):
    monkeypatch.setattr(main, "generator", CapturingGenerator())
    request = anonymous_request()
    request["source"]["exclusions"] = ["рис"]
    assert api_client.post("/api/v1/recipes/refine", json=request).status_code == 422


@pytest.mark.parametrize("field,values", [("steps", []), ("ingredients", []), ("ingredients", [{"name": "рис"}] * 41)])
def test_anonymous_source_is_bounded_before_generation(api_client, monkeypatch, field, values):
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    request = anonymous_request()
    request["recipe"][field] = values
    assert api_client.post("/api/v1/recipes/refine", json=request).status_code == 422
    assert not generator.calls


def test_authenticated_refinement_keeps_original_request_and_persists_settings(api_client, db_session, monkeypatch):
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    account = register(api_client)
    headers = auth(account["access_token"])
    source = api_client.post("/api/recipes/generate", headers=headers, json={
        "mode": "from_products", "products": ["рис", "томат"], "description": "быстрый обед",
        "preferences": ["без жарки"], "exclusions": ["молоко"],
        "equipment": ["Плита"], "request_context": "на двоих",
    }).json()
    generator.ingredients = [RecipeIngredient("рис", "100 г"), RecipeIngredient("томат", "1 шт.")]
    response = api_client.post(f"/api/recipes/{source['id']}/refine", headers=headers, json={
        "scope": "adjust", "instruction": "Добавь томат",
    })

    assert response.status_code == 200
    refined = response.json()
    assert refined["mode"] == "from_products"
    assert refined["input_products"] == ["рис", "томат"]
    assert refined["description"] == "быстрый обед"
    assert refined["request_preferences"] == ["без жарки"]
    assert refined["request_exclusions"] == ["молоко"]
    assert refined["equipment"] == ["Плита"]
    assert refined["request_context"] == "на двоих"
    assert generator.calls[-1][1] == ["рис", "томат"]
    assert db_session.scalar(select(func.count(RecipeRequestSetting.recipe_id))) == 4
    assert api_client.get(f"/api/recipes/{source['id']}", headers=headers).json()["ingredients"] == source["ingredients"]


def test_profile_and_request_exclusions_both_apply_to_refinement(api_client, monkeypatch):
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    account = register(api_client)
    headers = auth(account["access_token"])
    source = api_client.post("/api/recipes/generate", headers=headers, json={
        "mode": "preferences", "description": "обед", "exclusions": ["молоко"],
    }).json()
    for product, profile in [("молоко", []), ("яйцо", ["яйцо"])]:
        api_client.put("/api/profile", headers=headers, json={"exclusions": profile})
        generator.ingredients = [RecipeIngredient("рис", "100 г"), RecipeIngredient(product, "1 шт.")]
        response = api_client.post(f"/api/recipes/{source['id']}/refine", headers=headers, json={
            "scope": "adjust", "instruction": "Измени вкус",
        })
        assert response.status_code == 422
    assert len(api_client.get("/api/recipes/history", headers=headers).json()) == 1


def test_refinement_can_explicitly_clear_equipment_and_context(api_client, monkeypatch):
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    account = register(api_client)
    headers = auth(account["access_token"])
    source = api_client.post("/api/recipes/generate", headers=headers, json={
        "mode": "from_products", "products": ["рис"], "equipment": ["Плита"], "request_context": "на двоих",
    }).json()
    response = api_client.post(f"/api/recipes/{source['id']}/refine", headers=headers, json={
        "scope": "adjust", "instruction": "Поясни приготовление", "equipment": [], "request_context": "",
    })
    assert response.status_code == 200
    assert response.json()["equipment"] == []
    assert response.json()["request_context"] is None
    assert "Доступная техника" not in generator.calls[-1][3]
    assert "на двоих" not in generator.calls[-1][3]


@pytest.mark.parametrize("failure,status", [
    (GenerationBusy(), 503), (GenerationTimedOut(), 503),
    (RecipeSafetyCheckError("Ошибка проверки"), 503),
    (RecipeGenerationError("Ошибка генератора"), 503), (RecipeRefusedError(), 422),
])
def test_refinement_translates_runtime_failures_without_partial_recipe(api_client, monkeypatch, failure, status):
    async def fail(*_args):
        raise failure
    monkeypatch.setattr(main.generation_runner, "run", fail)
    response = api_client.post("/api/v1/recipes/refine", json=anonymous_request())
    assert response.status_code == status
    assert "ingredients" not in response.json()
    if isinstance(failure, RecipeRefusedError):
        assert response.json()["detail"]["code"] == "RECIPE_REFUSED"
