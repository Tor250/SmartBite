"""Точные названия двух видов рыбы без подмены запаса и скрытого состава."""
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
    "минтай": ("минтай", "минтая", "минтаем", "минтае", "филе минтая"),
    "треска": ("треска", "трески", "треску", "треской", "треске", "филе трески"),
}
EXACT_FORMS = [(name, form) for name, forms in FORMS.items() for form in forms]


class FishGenerator:
    """Синтетический ответ; вызовы поставщика и сети не выполняются."""

    def __init__(self, fish, *, instruction="Приготовьте указанные продукты.", extra=None, source=None):
        self.fish, self.instruction, self.extra = fish, instruction, extra
        self.source = source or [fish, "рис"]
        self.calls = 0

    def generate(self, *_args):
        self.calls += 1
        items = [RecipeIngredient(self.fish, "150 г"), RecipeIngredient("рис", "50 г")]
        if self.extra:
            items.append(RecipeIngredient(self.extra, "10 г"))
        return RecipeDraft("Ужин", items, 25, [RecipeStep(self.instruction)], [])

    def generate_from_text(self, *_args):
        return replace(self.generate(), source_products=list(self.source))


def command(fish, **changes):
    values = dict(mode="from_products", products=[fish, "рис"], description=None,
                  preferences=[], exclusions=["лук"])
    values.update(changes)
    return GenerateRecipeCommand(**values)


@pytest.mark.parametrize("fish", FORMS)
def test_fish_with_unrelated_exclusion(fish):
    generator = FishGenerator(fish)
    result = generate_recipe(command(fish), generator)
    assert generator.calls == 1
    assert result.input_products == [fish, "рис"]
    assert [item.name for item in result.ingredients] == [fish, "рис"]


@pytest.mark.parametrize("fish,form", EXACT_FORMS)
def test_exact_forms_preserve_the_named_kind(fish, form):
    assert canonical_name(form) == fish
    assert canonical_name(form) not in {"рыба", "лосось"}
    assert check_exclusions([form]).allowed
    assert check_ingredients([form, "рис"], ["лук"]).allowed
    assert mentioned_known_ingredients(form) == {fish}
    assert canonical_name("лосось") == canonical_name("сёмга") == "лосось"


@pytest.mark.parametrize("fish,form", EXACT_FORMS)
def test_named_kind_and_general_fish_exclusions_both_block(fish, form):
    for exclusion in (fish, "рыба"):
        result = check_ingredients([form], [exclusion])
        assert not result.allowed and "пищевое исключение" in result.reason
        assert contains_excluded_name("Приготовьте " + form + ".", [exclusion])
        with pytest.raises(RecipeRequestError) as failure:
            generate_recipe(command(form, exclusions=[exclusion]), FishGenerator(form))
        assert failure.value.reason_code == "excluded_ingredient"


@pytest.mark.parametrize("stock,ingredient", [
    ("минтай", "треска"), ("треска", "минтай"),
    ("рыба", "минтай"), ("рыба", "треска"),
    ("минтай", "рыба"), ("треска", "рыба"),
    ("лосось", "минтай"), ("треска", "лосось"),
])
def test_different_kinds_and_general_stock_are_not_substituted(stock, ingredient):
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(stock), FishGenerator(ingredient))
    assert failure.value.reason_code == "inventory_mismatch"


@pytest.mark.parametrize("fish", FORMS)
def test_short_fish_reference_uses_only_the_listed_ingredient(fish):
    instruction = "Приготовьте рыбу с рисом."
    result = generate_recipe(command(fish), FishGenerator(fish, instruction=instruction))
    assert result.steps[0].instruction == instruction
    assert result.ingredients[0].name == fish
    for hidden in ("лосося", "молоко", "оливковое масло"):
        with pytest.raises(RecipeRequestError) as failure:
            generate_recipe(command(fish), FishGenerator(fish, instruction="Добавьте " + hidden + "."))
        assert failure.value.reason_code == "ingredient_consistency"


@pytest.mark.parametrize("fish,other", [("минтай", "треска"), ("треска", "минтай")])
def test_one_kind_is_not_the_other_and_never_appears_only_in_steps(fish, other):
    assert check_ingredients([fish, "рис"], [other]).allowed
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(fish), FishGenerator(fish, instruction="Добавьте " + other + "."))
    assert failure.value.reason_code == "ingredient_consistency"


@pytest.mark.parametrize("name", [
    "минтай в панировке", "треска с неизвестным соусом", "минтай неизвестной марки",
    "треска/минтай", "треска тихоокеанская", "икра минтая", "печень трески", "мантай",
])
def test_unknown_products_qualifiers_and_compounds_remain_unknown(name):
    assert canonical_name(name) is None
    assert not check_ingredients([name], ["лук"]).allowed


@pytest.mark.parametrize("fish", FORMS)
def test_declared_brand_is_not_promoted_to_a_known_ingredient(fish):
    branded = "AGAMA филе " + ("минтая" if fish == "минтай" else "трески") + " мороженое 400 г"
    assert canonical_name(branded) is None
    assert not check_ingredients([branded], ["лук"]).allowed
    assert not check_ingredients([branded], ["рыба"]).allowed
    result = generate_recipe(command(branded, exclusions=[]),
                             FishGenerator(branded, instruction="Приготовьте рыбу с рисом."))
    assert result.ingredients[0].name == branded


@pytest.mark.parametrize("fish", FORMS)
@pytest.mark.parametrize("signed_in", [False, True])
def test_api_keeps_exact_kind_with_raw_typed_and_profile_inputs(api_client, monkeypatch, fish, signed_in):
    generator = FishGenerator(fish, instruction="Приготовьте рыбу с рисом.")
    monkeypatch.setattr(main, "generator", generator)
    endpoint, headers, exclusions = "/api/v1/recipes/generate", {}, ["лук"]
    if signed_in:
        headers = auth(register(api_client)["access_token"])
        assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["лук"]}).status_code == 200
        endpoint, exclusions = "/api/recipes/generate", []
    for source in ({"products": [fish, "рис"]}, {"products_text": fish + ", рис"}):
        response = api_client.post(endpoint, headers=headers,
                                   json={"mode": "from_products", "exclusions": exclusions, **source})
        assert response.status_code == 200
        result = response.json()
        assert result["input_products"] == [fish, "рис"]
        assert [item["name"] for item in result["ingredients"]] == [fish, "рис"]
    before = generator.calls
    denied = api_client.post(endpoint, headers=headers,
                             json={"mode": "from_products", "products": [fish, "рис"], "exclusions": ["рыба"]})
    assert denied.status_code == 422 and generator.calls == before + 1

    detail = denied.json().get("detail", denied.json().get("message", ""))
    assert isinstance(detail, str) and "пищевое исключение" in detail
