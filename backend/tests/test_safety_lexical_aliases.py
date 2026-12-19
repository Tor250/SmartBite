"""Регрессии обычного ввода без расширения медицинских правил."""
import pytest

from app.safety import canonical_name, check_ingredients, contains_excluded_name, mentioned_known_ingredients


@pytest.mark.parametrize("alias,canonical", [
    ("куриная грудка", "курица"),
    ("филе куриной грудки", "курица"),
    ("грудка куриная", "курица"),
    ("куриной грудкой", "курица"),
    ("куриного филе", "курица"),
    ("белый рис", "рис"),
    ("белого риса", "рис"),
    ("морковка", "морковь"),
    ("морковки", "морковь"),
    ("масло оливковое", "оливковое масло"),
    ("яиц", "яйцо"),
    ("хлеб ржаной", "ржаной хлеб"),
])
def test_reviewed_spellings_support_existing_canonical_names(alias, canonical):
    assert canonical_name(alias) == canonical
    assert check_ingredients([alias, "рис"], ["молоко"]).allowed
    denied = check_ingredients([alias], [canonical])
    assert not denied.allowed
    assert "пищевое исключение" in denied.reason


def test_new_spellings_are_found_in_steps_and_longest_phrase_wins():
    assert contains_excluded_name("Нарежьте куриную грудку.", ["курица"])
    assert contains_excluded_name("Добавьте масло оливковое.", ["оливковое масло"])
    assert mentioned_known_ingredients("Возьмите хлеб ржаной и морковку.") == {"ржаной хлеб", "морковь"}


@pytest.mark.parametrize("name", [
    "растительное масло", "паста", "мясо", "фарш",
    "рис варёный", "куриная грудка запечённая",
    "соус неизвестной марки", "смесь специй с неизвестным составом",
])
def test_ambiguous_categories_states_and_compounds_are_not_imported_from_nutrition(name):
    assert canonical_name(name) is None
    assert not check_ingredients([name], ["молоко"]).allowed


def _generator(steps=None, extra=None):
    from app.generator import RecipeDraft, RecipeIngredient, RecipeStep

    class Generator:
        def generate(self, *_args):
            ingredients = [RecipeIngredient("куриное филе", "200 г"), RecipeIngredient("рис", "100 г")]
            if extra:
                ingredients.append(RecipeIngredient(extra, "20 г"))
            return RecipeDraft("Куриное филе с рисом", ingredients, 25,
                               [RecipeStep(steps or "Подготовьте куриное филе и рис.")], [])
    return Generator()


@pytest.mark.parametrize("signed_in", [False, True])
def test_typed_breast_and_white_rice_survive_inventory_and_milk_exclusion(api_client, monkeypatch, signed_in):
    from app import main
    monkeypatch.setattr(main, "generator", _generator())
    parsed = api_client.post("/api/products/parse", json={"text": "куриная грудка белый рис"})
    assert parsed.status_code == 200
    assert parsed.json()["products"] == ["куриная грудка", "белый рис"]

    headers = {}
    endpoint = "/api/v1/recipes/generate"
    exclusions = ["молоко"]
    if signed_in:
        credentials = {"email": "lexical-demo@example.org", "password": "strong-pass-123"}
        assert api_client.post("/api/auth/register", json=credentials).status_code == 201
        code = api_client.mailbox.messages[-1][2]
        verified = api_client.post("/api/auth/email/verify", json={**credentials, "code": code})
        assert verified.status_code == 200
        headers = {"Authorization": "Bearer " + verified.json()["access_token"]}
        assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["молоко"]}).status_code == 200
        endpoint = "/api/recipes/generate"
        exclusions = []

    result = api_client.post(endpoint, headers=headers, json={
        "mode": "from_products", "products": parsed.json()["products"], "exclusions": exclusions,
    })
    assert result.status_code == 200
    assert [item["name"] for item in result.json()["ingredients"]] == ["куриное филе", "рис"]
    blocked = api_client.post(endpoint, headers=headers, json={
        "mode": "from_products", "products": parsed.json()["products"], "exclusions": ["курица"],
    })
    assert blocked.status_code == 422


@pytest.mark.parametrize("steps,extra", [
    ("Добавьте масло оливковое к куриному филе и рису.", None),
    (None, "молоко"),
    (None, "соус неизвестной марки"),
])
def test_known_spelling_does_not_allow_hidden_extra_or_unknown_ingredients(api_client, monkeypatch, steps, extra):
    from app import main
    monkeypatch.setattr(main, "generator", _generator(steps, extra))
    result = api_client.post("/api/v1/recipes/generate", json={
        "products": ["куриная грудка", "белый рис"], "exclusions": ["молоко"],
    })
    assert result.status_code == 422
    assert result.json()["code"] == "RECIPE_REJECTED"
