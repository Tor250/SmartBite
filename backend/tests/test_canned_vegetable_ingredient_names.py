"""Названия овощей, состояние запасов и согласованность шагов рецепта."""
from dataclasses import replace

import pytest

from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.generator import RecipeDraft, RecipeIngredient, RecipeStep
from app.safety import (
    canonical_name, check_exclusions, check_ingredients,
    contains_excluded_name, mentioned_known_ingredients,
)
from test_api import auth, register


FORMS = {
    "кукуруза": ["кукуруза", "кукурузы", "кукурузой"],
    "консервированная кукуруза": [
        "консервированная кукуруза", "консервированной кукурузы", "кукуруза консервированная",
    ],
    "зелёный горошек": ["зелёный горошек", "зеленого горошка", "горошек", "горошком"],
    "консервированный горошек": [
        "консервированный горошек", "консервированным горошком", "горошек консервированный",
        "консервированного зелёного горошка", "зеленый горошек консервированный",
    ],
}
EXACT_FORMS = [(canonical, form) for canonical, forms in FORMS.items() for form in forms]
GROUPS = {
    "кукуруза": {"кукуруза", "консервированная кукуруза"},
    "зелёный горошек": {"зелёный горошек", "консервированный горошек"},
}


class VegetableGenerator:
    """Один синтетический ответ без поставщика, сети и настоящих данных."""

    def __init__(self, ingredient, *, instruction="Смешайте указанные продукты.", source=None):
        self.ingredient = ingredient
        self.instruction = instruction
        self.source = source or [ingredient, "рис"]
        self.calls = 0

    def generate(self, *_args):
        self.calls += 1
        return RecipeDraft("Овощи с рисом", [RecipeIngredient(self.ingredient, "100 г"),
                                             RecipeIngredient("рис", "50 г")],
                           15, [RecipeStep(self.instruction)], [])

    def generate_from_text(self, *_args):
        return replace(self.generate(), source_products=list(self.source))


def command(ingredient, **changes):
    values = dict(mode="from_products", products=[ingredient, "рис"], description="Овощи с рисом",
                  preferences=[], exclusions=["лук"])
    values.update(changes)
    return GenerateRecipeCommand(**values)


@pytest.mark.parametrize("canonical,form", EXACT_FORMS)
def test_exact_name_forms_are_known_without_changing_their_state(canonical, form):
    assert canonical_name(form) == canonical
    assert check_exclusions([form]).allowed
    assert check_ingredients([form, "рис"], ["лук"]).allowed
    assert mentioned_known_ingredients(form) == {canonical}
    generator = VegetableGenerator(form)
    result = generate_recipe(command(form), generator)
    assert generator.calls == 1
    assert result.input_products == [form, "рис"]
    assert result.ingredients[0].name == form


@pytest.mark.parametrize("canonical,form", EXACT_FORMS)
def test_own_exclusion_blocks_the_ingredient_in_every_named_form(canonical, form):
    result = check_ingredients([form], [canonical])
    assert not result.allowed and "пищевое исключение" in result.reason
    assert contains_excluded_name("Добавьте " + form + ".", [canonical])
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(form, exclusions=[canonical]), VegetableGenerator(form))
    assert failure.value.reason_code == "excluded_ingredient"


@pytest.mark.parametrize("group,members", list(GROUPS.items()))
def test_general_food_exclusion_covers_only_its_named_variants(group, members):
    for member in members:
        assert not check_ingredients([member], [group]).allowed
    other = "зелёный горошек" if group == "кукуруза" else "кукуруза"
    assert check_ingredients([other], [group]).allowed
    assert check_ingredients([group], [next(item for item in members if item != group)]).allowed


@pytest.mark.parametrize("stock,ingredient", [
    ("кукуруза", "консервированная кукуруза"), ("консервированная кукуруза", "кукуруза"),
    ("зелёный горошек", "консервированный горошек"), ("консервированный горошек", "зелёный горошек"),
    ("кукуруза", "зелёный горошек"), ("консервированный горошек", "консервированная кукуруза"),
])
def test_stock_never_changes_food_kind_or_canned_state(stock, ingredient):
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(stock), VegetableGenerator(ingredient))
    assert failure.value.reason_code == "inventory_mismatch"


@pytest.mark.parametrize("ingredient,short", [
    ("консервированная кукуруза", "кукурузу"), ("консервированный горошек", "горошек"),
])
@pytest.mark.parametrize("mode", ["from_products", "preferences"])
def test_short_reference_uses_the_canned_ingredient_already_listed(ingredient, short, mode):
    instruction = "Смешайте " + short + " с рисом."
    result = generate_recipe(command(ingredient, mode=mode),
                             VegetableGenerator(ingredient, instruction=instruction))
    assert result.ingredients[0].name == ingredient
    assert result.steps[0].instruction == instruction
    for hidden in ["молоко", "яйцо", "оливковое масло"]:
        with pytest.raises(RecipeRequestError) as failure:
            generate_recipe(command(ingredient, mode=mode),
                            VegetableGenerator(ingredient, instruction="Добавьте " + hidden + "."))
        assert failure.value.reason_code == "ingredient_consistency"


@pytest.mark.parametrize("declared,hidden", [
    ("кукуруза", "консервированную кукурузу"), ("зелёный горошек", "консервированный горошек"),
    ("консервированный горошек", "кукурузу"), ("консервированная кукуруза", "зелёный горошек"),
])
def test_a_state_or_food_mentioned_only_in_steps_is_not_an_extra_ingredient(declared, hidden):
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(declared), VegetableGenerator(declared, instruction="Добавьте " + hidden + "."))
    assert failure.value.reason_code == "ingredient_consistency"


@pytest.mark.parametrize("name", [
    "кукуруза в неизвестном соусе", "горошек неизвестной марки", "кукуруза/горошек",
    "кукурузное масло с травами", "кукурузная мука с добавкой", "горох в соусе", "горошек замороженный в смеси",
    "Бондюэль кукуруза консервированная 340 г", "Бондюэль зелёный горошек Нежный 200 г",
])
def test_unknown_compounds_brands_and_other_states_stay_unknown(name):
    assert canonical_name(name) is None
    assert not check_ingredients([name], ["лук"]).allowed


@pytest.mark.parametrize("name,canonical,group,other", [
    ("кукурузное масло", "кукурузное масло", "кукуруза", "консервированная кукуруза"),
    ("кукурузная мука", "кукурузная мука", "кукуруза", "кукуруза"),
    ("горох", "горох", "бобовые", "зелёный горошек"),
    ("горошек замороженный", "замороженный горошек", "зелёный горошек", "консервированный горошек"),
])
def test_new_distinct_products_preserve_stock_and_exclusion(name, canonical, group, other):
    assert canonical_name(name) == canonical
    assert check_ingredients([name], ["лук"]).allowed
    for ban in (group, canonical):
        assert check_ingredients([name], [ban]).reason_code == "excluded_ingredient"
        assert not check_ingredients(["рис"], [ban], (name,)).allowed
    for stock, invented in [(name, other), (other, name)]:
        with pytest.raises(RecipeRequestError) as failure:
            generate_recipe(command(stock), VegetableGenerator(invented))
        assert failure.value.reason_code == "inventory_mismatch"


@pytest.mark.parametrize("ingredient,exclusion,short", [
    ("консервированная кукуруза", "кукуруза", "кукурузу"),
    ("консервированный горошек", "зелёный горошек", "горошек"),
])
@pytest.mark.parametrize("signed_in", [False, True])
def test_api_accepts_exact_inputs_and_preserves_guest_profile_exclusions(api_client, monkeypatch, ingredient, exclusion, short, signed_in):
    generator = VegetableGenerator(ingredient, instruction="Смешайте " + short + " с рисом.")
    monkeypatch.setattr(main, "generator", generator)
    endpoint, headers, exclusions = "/api/v1/recipes/generate", {}, ["лук"]
    if signed_in:
        headers = auth(register(api_client)["access_token"])
        assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["лук"]}).status_code == 200
        endpoint, exclusions = "/api/recipes/generate", []
    for mode in ["from_products", "preferences"]:
        for source in [{"products": [ingredient, "рис"]}, {"products_text": ingredient + ", рис"}]:
            response = api_client.post(endpoint, headers=headers,
                                       json={"mode": mode, "description": "Овощи с рисом", "exclusions": exclusions, **source})
            assert response.status_code == 200
            data = response.json()
            assert data["input_products"] == [ingredient, "рис"]
            assert [item["name"] for item in data["ingredients"]] == [ingredient, "рис"]
    before = generator.calls
    response = api_client.post(endpoint, headers=headers,
                               json={"mode": "from_products", "products": [ingredient, "рис"], "exclusions": [exclusion]})
    assert response.status_code == 422 and generator.calls == before + 1
