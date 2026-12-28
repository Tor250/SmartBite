"""Единые правила для гостя, профиля, повторного показа и общей ссылки."""
from dataclasses import replace
import json

import pytest
from sqlalchemy import select

from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.generator import DemoRecipeGenerator, StructuredRecipeGenerator
from app.models import GenerationDiagnostic, Recipe
from app.safety import (
    canonical_name, check_exclusions, check_ingredients, contains_excluded_name,
    mentioned_known_ingredients, resolve_exclusions,
)
from test_api import auth, register
from test_product_text_generation import Provider, payload


@pytest.mark.parametrize("name,form", [
    ("овсяная мука", "овсяной муки"), ("овсяная мука", "МУКА ИЗ ОВСА"),
    ("овсяные хлопья", "хлопья овсяные"), ("овсяные хлопья", "овсяными хлопьями"),
    ("овсяные хлопья", "Геркулес"), ("овсяная крупа", "овсяную крупу"),
    ("киноа", "киноа (сухая)"), ("чеснок", "чесноком"), ("кинза", "кинзой"),
])
def test_specific_product_names_pass_unrelated_checks_and_reject_their_own(name, form):
    assert canonical_name(form) == name
    assert mentioned_known_ingredients(form) == {name}
    assert check_ingredients([form], ["лук", "молоко", "орехи"]).allowed
    assert check_ingredients([form], [name]).reason_code == "excluded_ingredient"


@pytest.mark.parametrize("item,block", [
    ("мелко нарезанный укроп", "укроп"), ("свежая кинза", "зелень"),
    ("рубленые грецкие орехи", "орехи"), ("свежие груши", "груша"),
    ("измельчённые овсяные хлопья", "овёс"),
])
def test_checked_descriptors_do_not_create_stock_aliases(item, block):
    assert canonical_name(item) is None
    assert check_ingredients([item], ["молоко"]).allowed
    assert not check_ingredients([item], [block]).allowed


@pytest.mark.parametrize("name", [
    "рис (неизвестная добавка)", "овсяные хлопья с начинкой", "смесь орехов",
    "свежая неизвестная приправа", "соус", "овсяная каша с ягодами",
])
def test_entire_unresolved_ingredient_stays_unknown_with_active_rules(name):
    result = check_ingredients([name], ["лук"])
    assert not result.allowed and result.reason_code == "unverified_ingredient"
    assert name in result.reason and "Уточните" in result.reason
    assert check_ingredients([name], []).allowed


@pytest.mark.parametrize("words", [
    ["без орехов"], ["АЛЛЕРГИЯ НА ОРЕХИ"], ["орешки"], ["орех"], ["не добавлять орехи"],
    ["У меня аллергия на орехи."], ["аллергия: орехи"], ["не добавляй орехи"],
])
def test_general_rule_and_specific_names_are_directional(words):
    assert check_exclusions(words).allowed
    assert check_ingredients(["рис"], words).allowed
    for name in ("грецкий орех", "лесные орехи", "кешью", "миндальная мука", "арахис", "фисташки",
                 "кедровые орешки", "пекан", "макадамия", "бразильский орех"):
        assert check_ingredients([name], words).reason_code == "excluded_ingredient"
    assert check_ingredients(["кешью"], ["миндаль"]).allowed
    assert check_ingredients(["грецкий орех"], ["арахис"]).allowed
    assert check_ingredients(["арахис"], ["грецкие орехи"]).allowed
    assert check_ingredients(["орехи"], ["миндаль"]).reason_code == "unverified_ingredient"


@pytest.mark.parametrize("value", [
    "миндаль и кешью", "Без миндаля и кешью", "аллергия на миндаль, кешью", "Миндаль; КЕШЬЮ",
])
def test_named_list_blocks_only_the_selected_kinds(value):
    assert check_ingredients(["фундук"], [value]).allowed
    assert not check_ingredients(["кешью"], [value]).allowed
    assert not check_ingredients(["миндальная мука"], [value]).allowed
    assert contains_excluded_name("Заправьте миндальным маслом.", [value])


@pytest.mark.parametrize("phrase", [
    "молоко (яйцо)", "миндаль кроме кешью", "орехи или молоко", "орехи/рис", "без",
    "без миндаля и неизвестного продукта", "диабет", "не исключать молоко",
    "у меня нет аллергии на орехи", "не исключай орехи", "аллергия на миндаль или кешью",
])
def test_ambiguous_or_partial_exclusions_stop_before_any_model_call(phrase):
    provider = Provider()
    request = GenerateRecipeCommand("from_products", ["рис"], None, [], [phrase])
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(request, StructuredRecipeGenerator(provider))
    assert failure.value.reason_code == "unsupported_exclusion"
    assert not provider.calls and request.exclusions == [phrase]


@pytest.mark.parametrize("where", ["name", "title", "step"])
def test_direct_conflict_takes_priority_over_unknown_ingredient(where):
    names = ["неизвестная смесь", "рис"]
    text = ["Блюдо", "Приготовьте рис."]
    if where == "name":
        names.append("хлопья (с миндалём)")
    else:
        text[0 if where == "title" else 1] += " (с миндальной пастой)"
    result = check_ingredients(names, ["ОРЕХИ"], tuple(text))
    assert not result.allowed and result.reason_code == "excluded_ingredient"
    assert not contains_excluded_name("Положите в орехокол.", ["орехи"])


@pytest.mark.parametrize("name", ["овсяная мука", "овсяные хлопья", "овсяная крупа"])
def test_common_source_does_not_make_oat_products_interchangeable(name):
    for other in {"овсяная мука", "овсяные хлопья", "овсяная крупа"} - {name}:
        request = GenerateRecipeCommand("from_products", [name], None, [], ["орехи"])
        provider = Provider(payload(names=[other]))
        with pytest.raises(RecipeRequestError) as failure:
            generate_recipe(request, StructuredRecipeGenerator(provider))
        assert failure.value.reason_code == "inventory_mismatch"
        assert check_ingredients([other], [name]).allowed
    assert not check_ingredients([name], ["без овса"]).allowed
    assert check_ingredients([name], ["пшеница"]).allowed


@pytest.mark.parametrize("signed_in", [False, True])
def test_raw_generation_checks_oats_once_and_sends_only_food_names(
    api_client, db_session, monkeypatch, signed_in,
):
    provider = Provider(payload(
        source=["овсяной муки", "овсяных хлопьев"], names=["овсяная мука", "овсяные хлопья"],
        title="Лепёшки из овсяной муки", steps=[{"instruction": "Смешайте муку с овсяными хлопьями."}],
    ))
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    headers, endpoint = {}, "/api/v1/recipes/generate"
    exclusions = ["аллергия на орехи", "без лука и молока"]
    source = {"mode": "from_products", "products_text": "100 г овсяной муки и 50 г овсяных хлопьев"}
    if signed_in:
        headers = auth(register(api_client)["access_token"])
        endpoint = "/api/recipes/generate"
        assert api_client.put("/api/profile", headers=headers, json={"allergies": exclusions}).status_code == 200
    else:
        source["exclusions"] = exclusions
    response = api_client.post(endpoint, headers=headers, json=source)
    assert response.status_code == 200, response.text
    assert response.json()["input_products"] == ["овсяной муки", "овсяных хлопьев"]
    assert len(provider.calls) == 1
    sent = provider.calls[0][1]["description"]
    assert "миндаль" in sent and "арахис" in sent and "лук" in sent and "молоко" in sent
    assert "аллергия" not in sent
    if signed_in:
        assert api_client.get("/api/profile", headers=headers).json()["allergies"] == exclusions
        url = f"/api/recipes/{response.json()['id']}"
        assert api_client.get(url, headers=headers).status_code == 200
        assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["овёс"]}).status_code == 200
        assert api_client.get(url, headers=headers).status_code == 422
        assert api_client.get("/api/recipes/history", headers=headers).json()[0]["availability"] == "blocked"
        assert len(provider.calls) == 1


def test_preference_prompt_offers_only_checkable_non_excluded_examples():
    provider = Provider(payload(names=["овсяная мука"]))
    request = GenerateRecipeCommand("preferences", [], "завтрак", [], ["орехи", "молоко"])
    recipe = generate_recipe(request, StructuredRecipeGenerator(provider))
    assert len(provider.calls) == 1 and not recipe.missing_products
    sent = provider.calls[0][1]["description"]
    names = json.loads(sent.split("запасом пользователя. ")[1])
    assert {"овсяная мука", "овсяные хлопья"} <= set(names)
    assert not {"миндаль", "грецкий орех", "творог", "арахис"} & set(names)
    assert check_ingredients(names, request.exclusions).allowed


def test_checking_unfamiliar_name_neither_calls_reviewer_nor_turns_into_a_global_rule():
    class ApprovingReviewer:
        def check(self, *_args, **_kwargs):
            pytest.fail("Подтверждение модели не заменяет проверку неизвестного состава")

    before = resolve_exclusions(["неведомая смесь"])
    request = GenerateRecipeCommand("from_products", ["неведомая смесь"], None, [], ["орехи"],
                                    ai_review_enabled=True)
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(request, DemoRecipeGenerator(), ApprovingReviewer())
    assert failure.value.reason_code == "unverified_ingredient"
    assert resolve_exclusions(request.products) == before and before.unknown
    assert generate_recipe(replace(request, exclusions=[], ai_review_enabled=False), DemoRecipeGenerator()).title


@pytest.mark.parametrize("where", ["title", "step"])
def test_profile_change_closes_old_recipe_and_share_without_destroying_it(
    api_client, db_session, monkeypatch, where,
):
    account = register(api_client)
    headers = auth(account["access_token"])
    mention = "С миндальным маслом."
    row = Recipe(user_id=account["user_id"], mode="from_products", is_saved=True,
                 title=mention if where == "title" else "Рис", input_products=["рис"],
                 ingredients=[{"name": "рис", "quantity": "100 г"}],
                 steps=[{"instruction": mention if where == "step" else "Приготовьте рис."}])
    db_session.add(row)
    db_session.commit()
    url = f"/api/recipes/{row.id}"
    shared = api_client.post(url + "/share", headers=headers)
    assert shared.status_code == 200
    public = shared.json()["share_url"]
    assert api_client.get(public).status_code == 200
    monkeypatch.setattr(main, "generator", object())
    assert api_client.put("/api/profile", headers=headers, json={"allergies": ["орехи"]}).status_code == 200
    assert api_client.get(url, headers=headers).status_code == 422
    assert api_client.get(public).status_code == 404
    assert api_client.post(url + "/share", headers=headers).status_code == 422
    assert api_client.put(url + "/save", headers=headers).status_code == 422
    assert api_client.put(url + "/difficulty", headers=headers, json={"personal_difficulty": 3}).status_code == 422
    assert api_client.get("/api/recipes", headers=headers).json()[0]["availability"] == "blocked"
    assert api_client.get("/api/recipes/recommendations", headers=headers).json()["items"] == []
    assert api_client.put("/api/profile", headers=headers, json={"allergies": ["кешью"]}).status_code == 200
    assert api_client.get(public).status_code == 200
    assert api_client.get(url, headers=headers).status_code == 200


def test_wrong_spelling_and_unknown_composition_have_distinct_recovery_paths(
    api_client, db_session, monkeypatch,
):
    provider = Provider(payload(names=["неведомая смесь"]))
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))
    url = "/api/v1/recipes/generate"
    body = {"products": ["неведомая смесь"], "exclusions": ["молоко и ореххи"]}
    typo = api_client.post(url, json=body)
    assert typo.status_code == 422 and not provider.calls
    assert "«орехи»" in typo.json()["message"] and "вручную" in typo.json()["message"]
    body["exclusions"] = ["молоко и орехи"]
    mismatch = api_client.post(url, json=body)
    assert mismatch.status_code == 422 and len(provider.calls) == 1
    assert "Уточните" in mismatch.json()["message"] and "title" not in mismatch.json()
    reasons = db_session.scalars(select(GenerationDiagnostic.reason_code).order_by(GenerationDiagnostic.id)).all()
    assert reasons == ["unsupported_exclusion", "unverified_ingredient"]
    assert db_session.scalar(select(Recipe)) is None


@pytest.mark.parametrize("raw", [True, False])
def test_one_request_can_use_recognized_part_of_inventory_without_losing_source(raw):
    stock = ["рис", "соус без этикетки", "кешью", "укроп"]
    request = GenerateRecipeCommand("from_products", [] if raw else stock, None, [], ["орехи"],
                                    products_text=", ".join(stock) if raw else None)
    provider = Provider(payload(source=stock, names=["рис", "укроп"]))
    result = generate_recipe(request, StructuredRecipeGenerator(provider))
    assert result.input_products == stock and len(provider.calls) == 1
    sent = provider.calls[0][1]["description"]
    assert json.loads(sent.split("Сохрани весь исходный запас в source_products. ")[1]) == ["рис", "укроп"]
    # Подсказка не даёт разрешения придумать продукты или пропустить соус.
    for names, reason in [(["яблоко"], "inventory_mismatch"), (["соус без этикетки"], "unverified_ingredient"),
                          (["кешью"], "excluded_ingredient")]:
        with pytest.raises(RecipeRequestError) as failure:
            generate_recipe(request, StructuredRecipeGenerator(Provider(payload(source=stock, names=names))))
        assert failure.value.reason_code == reason


def test_generic_mention_in_text_needs_a_listed_kind_under_specific_exclusion():
    text = ("Салат", "Добавьте орехи.")
    assert check_ingredients(["рис"], ["миндаль"], text).reason_code == "unverified_ingredient"
    assert check_ingredients(["фундук"], ["миндаль"], text).allowed
    assert check_ingredients(["рубленые грецкие орехи"], ["миндаль"], text).allowed
    assert not check_ingredients(["фундук"], ["орехи"], text).allowed
    assert not check_ingredients(["миндаль"], ["миндаль"], text).allowed


@pytest.mark.parametrize("kind,other,group,phrase", [
    ("лосось", "минтай", "рыба", "Рыбное блюдо"),
    ("миндаль", "грецкий орех", "орехи", "Ореховая посыпка"),
])
def test_specific_exclusion_needs_a_named_kind_even_when_only_an_adjective_remains(kind, other, group, phrase):
    assert check_ingredients([group], [kind]).reason_code == "unverified_ingredient"
    assert check_ingredients(["рис"], [kind], (phrase,)).reason_code == "unverified_ingredient"
    assert check_ingredients([other], [kind], (phrase,)).allowed
    assert check_ingredients([other], [group], (phrase,)).reason_code == "excluded_ingredient"


def test_excluding_salmon_leaves_precise_alternatives_in_prompt():
    provider = Provider(payload(names=["треска"]))
    request = GenerateRecipeCommand("preferences", [], "ужин", [], ["исключи лосося"])
    generate_recipe(request, StructuredRecipeGenerator(provider))
    sent = provider.calls[0][1]["description"]
    names = json.loads(sent.split("запасом пользователя. ")[1])
    assert "рыба" not in names and "лосось" not in names
    assert {"треска", "минтай"} <= set(names)
    assert check_ingredients(names, request.exclusions).allowed
