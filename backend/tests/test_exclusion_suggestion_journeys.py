"""Гость и владелец видят подсказку и сами исправляют исключение до генерации."""
import pytest
from sqlalchemy import func, select

from app import main
from app.application.recipes import RecipeRequestError, generate_recipe
from app.generator import RecipeDraft, RecipeIngredient, RecipeStep
from app.models import GenerationDiagnostic, Recipe
from test_api import auth, register
from test_exclusion_error_guidance import RecordingGenerator, command


@pytest.mark.parametrize("wrong,right", [("арахисс", "арахис"), ("молокко", "молоко"), ("йогутр", "йогурт")])
def test_application_calls_provider_only_after_an_explicit_corrected_request(wrong, right):
    generator = RecordingGenerator()
    request = command(exclusions=[wrong])
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(request, generator)
    assert failure.value.reason_code == "unsupported_exclusion"
    assert "«" + right + "»" in str(failure.value)
    assert request.exclusions == [wrong] and generator.calls == []
    recipe = generate_recipe(command(exclusions=[right]), generator)
    assert recipe.title == "Рис" and len(generator.calls) == 1
    assert right in generator.calls[0] and wrong not in generator.calls[0]


@pytest.mark.parametrize("mode", ["from_products", "preferences"])
def test_guest_gets_hint_and_keeps_fail_closed_validation_until_manual_correction(api_client, db_session, monkeypatch, mode):
    generator = RecordingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    body = {"mode": mode, "products": ["рис"], "description": "Простой рис", "exclusions": ["арахисс"]}
    failed = api_client.post("/api/v1/recipes/generate", json=body)
    assert failed.status_code == 422 and generator.calls == []
    message = failed.json()["message"]
    assert "для «арахисс» — «арахис»" in message and "вручную" in message
    assert body["exclusions"] == ["арахисс"]
    diagnostic, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert diagnostic.reason_code == "unsupported_exclusion" and diagnostic.stage == "input"
    body["exclusions"] = ["арахис"]
    successful = api_client.post("/api/v1/recipes/generate", json=body)
    assert successful.status_code == 200 and len(generator.calls) == 1


def test_profile_values_are_not_rewritten_by_hints_and_known_exclusion_still_blocks_result(api_client, db_session, monkeypatch):
    generator = RecordingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    headers = auth(register(api_client)["access_token"])
    profile = api_client.put("/api/profile", headers=headers, json={"allergies": ["молокко"], "exclusions": ["арахисс"]})
    assert profile.status_code == 200
    source = {"mode": "from_products", "products": ["рис"]}
    failed = api_client.post("/api/recipes/generate", headers=headers, json=source)
    assert failed.status_code == 422 and generator.calls == []
    detail = failed.json()["detail"]
    assert isinstance(detail, str) and "«молоко»" in detail and "«арахис»" in detail
    assert db_session.scalar(select(func.count(Recipe.id))) == 0
    unchanged = api_client.get("/api/profile", headers=headers).json()
    assert unchanged["allergies"] == ["молокко"] and unchanged["exclusions"] == ["арахисс"]
    assert api_client.put("/api/profile", headers=headers, json={"allergies": ["молоко"], "exclusions": ["арахис"]}).status_code == 200
    assert api_client.post("/api/recipes/generate", headers=headers, json=source).status_code == 200
    assert len(generator.calls) == 1

    class MilkGenerator(RecordingGenerator):
        def generate(self, mode, products, preferences, description):
            self.calls.append(description)
            return RecipeDraft("Рис с молоком", [RecipeIngredient("рис", "100 г"), RecipeIngredient("молоко", "100 г")],
                               15, [RecipeStep("Сварите рис с молоком.")], [])
    unsafe = MilkGenerator()
    monkeypatch.setattr(main, "generator", unsafe)
    assert api_client.post("/api/recipes/generate", headers=headers, json=source).status_code == 422
    assert len(unsafe.calls) == 1
    assert db_session.scalar(select(func.count(Recipe.id))) == 1
