"""Проверки выбора продукта без угадывания состава и без внешних запросов."""
from collections import defaultdict
import json
from pathlib import Path
import pytest
from app import nutrition, nutrition_api
from app.models import Recipe, RecipeNutritionSettings
from app.nutrition import BY_ID, CATALOG, CHOICE_GROUPS, OpenFoodFactsCatalog, estimate, find_product, normalized, resolve_product, search_catalog
from test_api import register, auth


@pytest.mark.parametrize("name",["мясо","МЯСА","рыба","курица","фарш","свинина","говядина","индейка","сыр","масло","овсянка"])
def test_general_names_need_choice_and_have_no_invented_calories(name):
    result=estimate([{"name":name,"grams":100.0}],1,OpenFoodFactsCatalog(opener=lambda *_a,**_k:pytest.fail("Лишняя сеть")))
    row=result["items"][0]
    assert result["complete"] is False and result["per_serving"] is None
    assert row["food_id"] is None and row["product"] is None and row["nutrients"] is None
    assert row["match_status"]=="needs_choice" and row["candidate_ids"] and row["match_message"]
    assert all(value in BY_ID for value in row["candidate_ids"])


@pytest.mark.parametrize("name,food_id",[
    ("  ФИЛЕ КУРИНОЙ ГРУДКИ ","usda:171077"),("помидоров","usda:170457"),
    ("рис отварной","usda:168878"),("сухой рис","usda:168877"),
    ("вареные яйца","usda:173424"),("говяжий фарш 5%","usda:171790"),
    ("овсяная каша на воде","usda:173905"),("овсяные хлопья","usda:173904"),
])
def test_specific_synonyms_are_exact_and_respect_product_state(name,food_id):
    assert find_product(name)["id"]==food_id
    assert resolve_product(name)["match_status"]=="matched"


def test_unknown_or_compound_product_is_not_fuzzily_mapped_to_known_food():
    for name in ("мясо неизвестного вида жареное","рис с молоком","яйцо шоколадное","помидорный кетчуп","редкий ингредиент"):
        assert find_product(name) is None
        row=resolve_product(name)
        assert row["match_status"]=="unknown" and row["candidate_ids"]==[]


def test_catalog_is_curated_with_unique_aliases_and_complete_source_records():
    body=json.loads((Path(nutrition.__file__).parent/"data/nutrition.json").read_text())
    assert len(CATALOG)==46 and len(BY_ID)==46
    assert body["sha256"]=="b80817294b8850530aaedf2e515c02593b1824f763a0ff356e5c2081643e6fd0"
    aliases=defaultdict(set)
    for food in CATALOG:
        assert food["source_description"] and food["source_url"].endswith(food["id"].split(":")[1]+"/nutrients")
        assert set(food["per_100g"])=={"kcal","protein","fat","carbs"}
        for name in [food["name"],*food["aliases"]]:
            aliases[normalized(name)].add(food["id"])
    assert all(len(values)==1 for values in aliases.values())
    assert all(food_id in BY_ID for group in CHOICE_GROUPS for food_id in group["ids"])
    assert all(find_product(name)["id"]==next(iter(values)) for name,values in aliases.items())


def test_duplicate_exact_aliases_never_select_first_match(monkeypatch):
    first={**CATALOG[0],"id":"test:a","aliases":["совпало"],"name":"А"}
    second={**CATALOG[1],"id":"test:b","aliases":["совпало"],"name":"Б"}
    monkeypatch.setattr(nutrition,"CATALOG",[first,second])
    assert find_product("совпало") is None
    resolution=resolve_product("совпало")
    assert resolution["match_status"]=="needs_choice" and resolution["candidate_ids"]==["test:a","test:b"]


def test_search_supports_general_names_and_synonyms_without_choosing_for_user(api_client):
    products=api_client.get("/api/nutrition/catalog?q=МЯСО").json()
    assert {row["id"] for row in products}==set(resolve_product("мясо")["candidate_ids"])
    assert len(products)>1 and all("мясо" in row["search_terms"] for row in products)
    assert api_client.get("/api/nutrition/catalog?q=сыр").json()[0]["id"]=="usda:170845"
    assert len(api_client.get("/api/nutrition/catalog?q=сыр").json())==1
    assert api_client.get("/api/nutrition/catalog?q=свинина").json()[0]["id"]=="usda:168249"
    assert api_client.get("/api/nutrition/catalog?q=вареный рис").json()[0]["id"]=="usda:168878"
    assert api_client.get("/api/nutrition/catalog?q=неизвестный материал").json()==[]


def test_explicit_choice_and_label_are_required_before_completing_general_food(api_client):
    body={"items":[{"name":"мясо","quantity":"100 г"}],"servings":2}
    unresolved=api_client.post("/api/nutrition/estimate",json=body).json()
    assert unresolved["items"][0]["match_status"]=="needs_choice" and unresolved["per_serving"] is None
    body["items"][0]["food_id"]="usda:171767"
    chosen=api_client.post("/api/nutrition/estimate",json=body).json()
    assert chosen["complete"] and chosen["items"][0]["match_status"]=="selected"
    assert chosen["per_serving"]["kcal"]==round(BY_ID["usda:171767"]["per_100g"]["kcal"]/2,1)
    body["items"][0].pop("food_id")
    body["items"][0]["label"]={"name":"Синтетическая этикетка","kcal":240.0,"protein":20.0,"fat":15.0,"carbs":0.0}
    label=api_client.post("/api/nutrition/estimate",json=body).json()
    assert label["complete"] and label["items"][0]["food_id"]=="manual"
    assert label["per_serving"]["kcal"]==120


def test_partially_known_food_and_actual_zero_stay_different():
    labels=OpenFoodFactsCatalog()
    partial=estimate([{"name":"рис","grams":100.0},{"name":"мясо","grams":100.0}],1,labels)
    assert partial["total"]["kcal"]==BY_ID["usda:168877"]["per_100g"]["kcal"]
    assert partial["missing"]==["мясо"] and partial["per_serving"] is None
    zero=estimate([{"name":"вода","grams":100.0}],1,labels)
    assert zero["complete"] and zero["per_serving"]["kcal"]==0


def test_saved_explicit_choice_survives_reopen_without_changing_original_ingredient(api_client,db_session,monkeypatch):
    account=register(api_client)
    headers=auth(account["access_token"])
    recipe=Recipe(user_id=account["user_id"],mode="from_products",title="Блюдо с мясом",
                  ingredients=[{"name":"мясо","quantity":"100 г"}],steps=[{"instruction":"Приготовьте мясо.","duration_minutes":20}])
    db_session.add(recipe);db_session.commit()
    url=f"/api/recipes/{recipe.id}/nutrition"
    initial=api_client.get(url,headers=headers).json()
    assert initial["result"]["items"][0]["match_status"]=="needs_choice"
    body={"items":[{"name":"мясо","quantity":"100 г","grams":100.0}],"servings":2}
    partial=api_client.put(url,headers=headers,json=body).json()
    assert partial["result"]["complete"] is False
    assert db_session.get(RecipeNutritionSettings,recipe.id).kcal_per_serving is None
    body["items"][0]["food_id"]="usda:168249"
    selected=api_client.put(url,headers=headers,json=body)
    assert selected.status_code==200 and selected.json()["result"]["complete"]
    db_session.expire_all()
    assert api_client.get(url,headers=headers).json()==selected.json()
    assert db_session.get(Recipe,recipe.id).ingredients==[{"name":"мясо","quantity":"100 г"}]
    assert db_session.get(RecipeNutritionSettings,recipe.id).kcal_per_serving==selected.json()["result"]["per_serving"]["kcal"]
    body["items"][0]["food_id"]=None
    assert api_client.put(url,headers=headers,json=body).json()["result"]["complete"] is False
    assert db_session.get(RecipeNutritionSettings,recipe.id).kcal_per_serving is None
