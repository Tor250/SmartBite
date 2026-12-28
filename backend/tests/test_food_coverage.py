"""Покрытие новых продуктов проверяется независимо от ответа генератора."""
import pytest

from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.food_catalog import CATALOG, COLLECTION_NAMES, FLOUR_FORMS
from app.generator import StructuredRecipeGenerator
from app.safety import (
    ALIASES, canonical_name, check_exclusions, check_ingredients,
    mentioned_known_ingredients, preferred_stock, resolve_exclusions, suggested_ingredients,
)
from test_api import auth, register
from test_product_text_generation import Provider, payload


def test_catalog_is_usable_end_to_end_and_keeps_each_identity():
    assert len(ALIASES) > 300
    for name, *forms in CATALOG:
        for form in (name, *forms):
            assert canonical_name(form) == name, form
            assert mentioned_known_ingredients(form) == {name}, form
            assert check_ingredients([form], []).allowed, form
            result = check_ingredients([form], ["алкоголь"])
            assert result.allowed == (name not in COLLECTION_NAMES), form
            assert check_ingredients([form], ["без " + name]).reason_code == "excluded_ingredient", form
            assert not check_ingredients(["рис"], [name], ("Добавьте " + form + ".",)).allowed, form


@pytest.mark.parametrize("ban,blocked,other", [
    ("без фруктов", "спелое киви", "цветная капуста"),
    ("не добавляй цитрусовые", "мандарином", "груша"),
    ("аллергия на ягоды", "замороженная малина", "груша"),
    ("клубника", "клубнику", "черника"),
    ("грибы", "вешенками", "промытый шпинат"),
    ("бобовые", "мука из нута", "сельдерей"),
    ("без арахиса", "земляной орех", "красная фасоль"),
    ("кунжут", "кунжутного масла", "рапсовое масло"),
    ("морепродукты", "кальмаров", "свинина"),
    ("рыба", "охлаждённое филе форели", "индейка"),
    ("форель", "форели", "тунец"),
    ("молоко", "сыр моцарелла", "пшено"),
    ("сыр", "адыгейским сыром", "кефир"),
    ("зелень", "руколу", "белокочанную капусту"),
    ("лук", "порей", "чеснок"),
    ("пшеница", "полбяной муки", "пшено"),
    ("ячмень", "перловой крупы", "гречку"),
    ("курица", "куриные бёдра", "индюшатина"),
    ("горох", "консервированный горошек", "гречневая мука"),
])
def test_general_rule_stops_member_in_composition_and_steps_but_leaves_others(ban, blocked, other):
    assert check_exclusions([ban]).allowed
    assert check_ingredients([blocked], [ban]).reason_code == "excluded_ingredient"
    assert check_ingredients(["вода"], [ban], (blocked,)).reason_code == "excluded_ingredient"
    assert check_ingredients([other], [ban]).allowed


def test_source_and_flour_cannot_be_substituted_and_short_step_names_stay_precise():
    for source, (flour, *forms) in FLOUR_FORMS.items():
        assert check_ingredients([forms[-1]], [source]).reason_code == "excluded_ingredient"
        assert check_ingredients([source], [flour]).allowed == (source != "пшеница")
        assert check_ingredients([flour], ["мука"]).reason_code == "excluded_ingredient"
        for stock, invented in [(source, flour), (flour, source)]:
            with pytest.raises(RecipeRequestError) as error:
                cook(stock, invented, "Приготовьте.")
            assert error.value.reason_code == "inventory_mismatch"
        assert cook(forms[-1], flour, "Просейте муку.").ingredients[0].name == flour


def cook(stock, name, instruction, exclusions=("алкоголь",)):
    provider = Provider(payload(source=[stock], names=[name], steps=[{"instruction": instruction}]))
    command = GenerateRecipeCommand("from_products", [stock], None, [], list(exclusions))
    return generate_recipe(command, StructuredRecipeGenerator(provider))


@pytest.mark.parametrize("stock,name,step", [
    ("форели", "форель", "Приготовьте рыбу."),
    ("рис басмати", "рис басмати", "Промойте рис."),
    ("персики", "персик", "Нарежьте фрукты."),
    ("чёрной смородины", "чёрная смородина", "Разомните ягоды."),
    ("ГОЛУБИКА", "голубика", "Переложите ягоды в миску."),
    ("МУКА ИЗ РИСА", "рисовая мука", "Просейте муку."),
])
def test_steps_can_refer_to_listed_kind(stock, name, step):
    assert cook(stock, name, step).ingredients[0].name == name


def test_short_reference_is_not_a_permission_to_invent_a_different_product():
    for stock, step in [("мука из риса", "Промойте рис."), ("форель", "Нарежьте тунца."),
                        ("пшеница", "Просейте муку."), ("черника", "Добавьте малину.")]:
        with pytest.raises(RecipeRequestError) as error:
            cook(stock, stock, step)
        assert error.value.reason_code == "ingredient_consistency"
    assert not check_ingredients(["пшеница"], ["пшеничная мука"]).allowed
    assert check_ingredients(["рисовая мука"], ["рис басмати"], ("Просейте рисовую муку.",)).allowed


def test_only_named_products_can_resolve_a_group_under_an_exclusion():
    for group in COLLECTION_NAMES:
        assert check_ingredients([group], ["лук"]).reason_code == "unverified_ingredient"
    assert check_ingredients(["рис"], ["клубника"], ("Добавьте ягоды.",)).reason_code == "unverified_ingredient"
    assert check_ingredients(["черника"], ["клубника"], ("Добавьте ягоды.",)).allowed
    assert check_ingredients(["черника"], ["клубника"], ("Добавьте клубничное пюре.",)).reason_code == "excluded_ingredient"
    rules = resolve_exclusions(["без фруктов и молока", "аллергия на рыбу"])
    assert not rules.unknown
    assert {"фета", "грейпфрут", "курага", "тунец"} <= rules.blocked
    names = suggested_ingredients(rules)
    assert "булгур" in names and not set(names) & (rules.blocked | COLLECTION_NAMES)
    assert check_ingredients(names, list(rules.names)).allowed
    assert preferred_stock(["булгур", "киви", "ряженка", "смесь ягод"], None, rules) == ["булгур"]


@pytest.mark.parametrize("item", [
    "малина в сиропе", "клубника (с добавками)", "приправа из паприки и чеснока",
    "яблочно-ореховая смесь", "хлопья с малиной", "неизвестный сорт", "окунь в панировке",
    "пралине", "любимый соус", "свежий соус с тимьяном", "печенье из рисовой муки",
])
def test_user_or_model_cannot_whitelist_an_opaque_composition(item):
    assert check_ingredients([item], ["алкоголь"]).reason_code == "unverified_ingredient"
    assert check_ingredients([item], []).allowed
    assert check_ingredients([item], ["алкоголь"]).reason_code == "unverified_ingredient"


@pytest.mark.parametrize("item, exclusion", [
    ("сухих овсяных хлопьев", "овёс"),
    ("сухого гороха", "бобовые"),
    ("овсяные хлопья сухие", "овсяные хлопья"),
])
def test_reviewed_dry_product_is_checked_as_a_whole(item, exclusion):
    assert check_ingredients([item], ["молоко"]).allowed
    assert check_ingredients([item], [exclusion]).reason_code == "excluded_ingredient"


@pytest.mark.parametrize("item", ["сухие макароны", "макарон сухих", "сухое молоко"])
def test_unlisted_dry_product_does_not_inherit_the_base_composition(item):
    assert check_ingredients([item], []).allowed
    assert check_ingredients([item], ["цитрусовые"]).reason_code == "unverified_ingredient"
    assert check_ingredients([item], ["макароны", "молоко"]).reason_code == "excluded_ingredient"


@pytest.mark.parametrize("signed_in", [False, True])
def test_raw_generation_and_reopening_use_same_groups(api_client, monkeypatch, signed_in):
    headers, endpoint = {}, "/api/v1/recipes/generate"
    form = {"mode": "from_products", "products_text": "100 г голубики, 50 г творога"}
    if signed_in:
        headers = auth(register(api_client)["access_token"])
        endpoint = "/api/recipes/generate"
        assert api_client.put("/api/profile", headers=headers, json={"allergies": ["цитрусовые"]}).status_code == 200
    else:
        form["exclusions"] = ["цитрусовые"]
    provider = Provider(payload(
        source=["голубики", "творога"], names=["голубика", "творог"],
        title="Творог с голубикой", steps=[{"instruction": "Промойте ягоды и смешайте с творогом."}],
    ))
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    response = api_client.post(endpoint, headers=headers, json=form)
    assert response.status_code == 200
    assert len(provider.calls) == 1
    if signed_in:
        url = f"/api/recipes/{response.json()['id']}"
        assert api_client.get(url, headers=headers).status_code == 200
        assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["ягоды"]}).status_code == 200
        assert api_client.get(url, headers=headers).status_code == 422
        assert len(provider.calls) == 1
    else:
        form["exclusions"] = ["ягоды"]
        assert api_client.post(endpoint, json=form).status_code == 422
