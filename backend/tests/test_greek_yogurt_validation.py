"""Точные названия греческого йогурта: состав, запас и прежние пищевые исключения."""
import pytest

from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.generator import RecipeDraft, RecipeIngredient, RecipeStep
from app.safety import canonical_name, check_exclusions, check_ingredients, contains_excluded_name, mentioned_known_ingredients
from test_api import auth, register

FORMS = ("греческий йогурт", "греческого йогурта", "греческим йогуртом", "греческом йогурте",
         "йогурт греческий", "йогурта греческого", "йогуртом греческим")


class YogurtGenerator:
    def __init__(self, ingredient="греческий йогурт", instruction=None, extra=None):
        self.ingredient = ingredient
        self.instruction = instruction or "Смешайте греческий йогурт с огурцом."
        self.extra = extra
        self.calls = 0

    def generate(self, *_args):
        self.calls += 1
        items = [RecipeIngredient(self.ingredient, "100 г"), RecipeIngredient("огурец", "100 г")]
        if self.extra:
            items.append(RecipeIngredient(self.extra, "10 г"))
        return RecipeDraft("Соус с огурцом", items, 5, [RecipeStep(self.instruction)], [])

    def generate_from_text(self, *_args):
        from dataclasses import replace
        return replace(self.generate(), source_products=["греческий йогурт", "огурец"])


def command(**changes):
    fields = dict(mode="from_products", products=["греческий йогурт", "огурец"],
                  description=None, preferences=[], exclusions=["лук"])
    fields.update(changes)
    return GenerateRecipeCommand(**fields)


def test_greek_yogurt_passes_with_an_unrelated_explicit_exclusion():
    generator = YogurtGenerator()
    result = generate_recipe(command(), generator)
    assert generator.calls == 1 and result.ingredients[0].name == "греческий йогурт"


@pytest.mark.parametrize("form", FORMS)
def test_exact_greek_forms_are_known_and_remain_distinct_from_plain_yogurt(form):
    assert canonical_name(form) == "греческий йогурт"
    assert canonical_name(form) != canonical_name("йогурт")
    assert check_exclusions([form]).allowed
    assert check_ingredients([form, "огурец"], ["лук"]).allowed


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("exclusion", ["молоко", "йогурт", "греческий йогурт"])
def test_milk_yogurt_and_specific_greek_exclusions_block_each_known_form(form, exclusion):
    result = check_ingredients([form], [exclusion])
    assert not result.allowed and "пищевое исключение" in result.reason
    assert contains_excluded_name("Добавьте " + form + ".", [exclusion])


def test_greek_only_exclusion_does_not_mean_a_request_to_exclude_all_plain_yogurt():
    assert check_ingredients(["йогурт", "огурец"], ["греческий йогурт"]).allowed
    assert not check_ingredients(["йогурт"], ["молоко"]).allowed


@pytest.mark.parametrize("instruction", ["Смешайте йогурт с огурцом.", "Соедините огурец с йогуртом."])
def test_short_reference_in_a_step_refers_to_the_listed_greek_ingredient(instruction):
    result = generate_recipe(command(), YogurtGenerator(instruction=instruction))
    assert result.ingredients[0].name == "греческий йогурт"
    assert result.steps[0].instruction == instruction
    assert mentioned_known_ingredients("греческий йогурт и огурец") == {"греческий йогурт", "огурец"}


@pytest.mark.parametrize("stock,ingredient", [("йогурт", "греческий йогурт"), ("греческий йогурт", "йогурт")])
def test_plain_and_greek_yogurt_cannot_replace_one_another_in_stock(stock, ingredient):
    model = YogurtGenerator(ingredient, instruction="Смешайте " + ingredient + " с огурцом.")
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(products=[stock, "огурец"]), model)
    assert failure.value.reason_code == "inventory_mismatch"


@pytest.mark.parametrize("extra,instruction", [
    (None, "Добавьте молоко к греческому йогурту и огурцу."),
    ("кефир", None), ("неизвестный соус", None),
])
def test_new_known_name_does_not_admit_hidden_extra_or_unknown_ingredients(extra, instruction):
    with pytest.raises(RecipeRequestError):
        generate_recipe(command(), YogurtGenerator(extra=extra, instruction=instruction))


@pytest.mark.parametrize("name", [
    "растительный греческий йогурт", "греческий йогурт неизвестной марки", "греческий йогурт с неизвестным наполнителем",
    "греческий йогурт/кефир", "гречаский йогурт",
])
def test_unknown_qualifiers_compounds_and_typos_are_not_accepted_as_exact_known_names(name):
    assert canonical_name(name) is None
    assert not check_ingredients([name], ["лук"]).allowed


@pytest.mark.parametrize("signed_in", [False, True])
def test_api_keeps_greek_name_with_typed_and_raw_inputs_and_profile_exclusions(api_client, monkeypatch, signed_in):
    generator = YogurtGenerator(instruction="Смешайте йогурт с огурцом.")
    monkeypatch.setattr(main, "generator", generator)
    headers, endpoint, exclusions = {}, "/api/v1/recipes/generate", ["лук"]
    if signed_in:
        headers = auth(register(api_client)["access_token"])
        assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["лук"]}).status_code == 200
        endpoint, exclusions = "/api/recipes/generate", []
    for source in ({"products": ["греческий йогурт", "огурец"]}, {"products_text": "греческий йогурт, огурец"}):
        response = api_client.post(endpoint, headers=headers, json={"mode": "from_products", "exclusions": exclusions, **source})
        assert response.status_code == 200
        result = response.json()
        assert result["input_products"] == ["греческий йогурт", "огурец"]
        assert result["ingredients"][0]["name"] == "греческий йогурт"
    denied = api_client.post(endpoint, headers=headers, json={"products": ["греческий йогурт", "огурец"], "exclusions": ["молоко"]})
    assert denied.status_code == 422
