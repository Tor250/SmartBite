"""Проверки падежных форм КБЖУ без угадывания вида и состава продуктов."""
import pytest

from app.models import Recipe
from app.nutrition import BY_ID, OpenFoodFactsCatalog, estimate, resolve_product
from app.safety import canonical_name, check_ingredients
from test_api import auth, register

CASE_FORMS = [
    [
        "свиной вырезки",
        "usda:168249"
    ],
    [
        "огурцом",
        "usda:168409"
    ],
    [
        "огурцами",
        "usda:168409"
    ],
    [
        "сухого риса",
        "usda:168877"
    ],
    [
        "сухого белого риса",
        "usda:168877"
    ],
    [
        "варёного риса",
        "usda:168878"
    ],
    [
        "отварного риса",
        "usda:168878"
    ],
    [
        "белого варёного риса",
        "usda:168878"
    ],
    [
        "муки",
        "usda:168894"
    ],
    [
        "пшеничной муки",
        "usda:168894"
    ],
    [
        "сахара",
        "usda:169655"
    ],
    [
        "овсяной крупы",
        "usda:169705"
    ],
    [
        "макарон",
        "usda:169736"
    ],
    [
        "сухих макарон",
        "usda:169736"
    ],
    [
        "луком",
        "usda:170000"
    ],
    [
        "репчатым луком",
        "usda:170000"
    ],
    [
        "картофелем",
        "usda:170026"
    ],
    [
        "картошкой",
        "usda:170026"
    ],
    [
        "морковку",
        "usda:170393"
    ],
    [
        "морковкой",
        "usda:170393"
    ],
    [
        "морковью",
        "usda:170393"
    ],
    [
        "помидорами",
        "usda:170457"
    ],
    [
        "томатами",
        "usda:170457"
    ],
    [
        "гречки",
        "usda:170685"
    ],
    [
        "гречневой крупы",
        "usda:170685"
    ],
    [
        "сухой гречки",
        "usda:170685"
    ],
    [
        "сухой гречневой крупы",
        "usda:170685"
    ],
    [
        "варёной гречки",
        "usda:170686"
    ],
    [
        "отварной гречки",
        "usda:170686"
    ],
    [
        "моцареллы",
        "usda:170845"
    ],
    [
        "сыра моцарелла",
        "usda:170845"
    ],
    [
        "подсолнечного масла",
        "usda:171025"
    ],
    [
        "масла подсолнечного",
        "usda:171025"
    ],
    [
        "молока",
        "usda:171265"
    ],
    [
        "йогурта",
        "usda:171284"
    ],
    [
        "натурального йогурта",
        "usda:171284"
    ],
    [
        "куриного яйца",
        "usda:171287"
    ],
    [
        "куриных яиц",
        "usda:171287"
    ],
    [
        "сырого яйца",
        "usda:171287"
    ],
    [
        "сырых яиц",
        "usda:171287"
    ],
    [
        "оливкового масла",
        "usda:171413"
    ],
    [
        "масла оливкового",
        "usda:171413"
    ],
    [
        "запечённой куриной грудки",
        "usda:171477"
    ],
    [
        "куриной грудки запечённой",
        "usda:171477"
    ],
    [
        "яблока",
        "usda:171688"
    ],
    [
        "яблок",
        "usda:171688"
    ],
    [
        "говяжьей вырезки",
        "usda:171767"
    ],
    [
        "говяжьего фарша 5%",
        "usda:171790"
    ],
    [
        "говяжьего фарша 5% жира",
        "usda:171790"
    ],
    [
        "трески",
        "usda:171955"
    ],
    [
        "сырой трески",
        "usda:171955"
    ],
    [
        "молока 2%",
        "usda:172205"
    ],
    [
        "молока 2 %",
        "usda:172205"
    ],
    [
        "куриного бедра с кожей",
        "usda:172385"
    ],
    [
        "чечевицы",
        "usda:172420"
    ],
    [
        "сухой чечевицы",
        "usda:172420"
    ],
    [
        "ржаного хлеба",
        "usda:172684"
    ],
    [
        "хлеба ржаного",
        "usda:172684"
    ],
    [
        "пшеничного хлеба",
        "usda:172686"
    ],
    [
        "солёного сливочного масла",
        "usda:173410"
    ],
    [
        "сливочного масла солёного",
        "usda:173410"
    ],
    [
        "варёного яйца",
        "usda:173424"
    ],
    [
        "варёных яиц",
        "usda:173424"
    ],
    [
        "яиц вкрутую",
        "usda:173424"
    ],
    [
        "несолёного сливочного масла",
        "usda:173430"
    ],
    [
        "сливочного масла несолёного",
        "usda:173430"
    ],
    [
        "соли",
        "usda:173468"
    ],
    [
        "куриного бедра без кожи",
        "usda:173627"
    ],
    [
        "воды",
        "usda:173647"
    ],
    [
        "минтая",
        "usda:173725"
    ],
    [
        "сырого минтая",
        "usda:173725"
    ],
    [
        "овсяных хлопьев",
        "usda:173904"
    ],
    [
        "сухих овсяных хлопьев",
        "usda:173904"
    ],
    [
        "овсяной каши на воде",
        "usda:173905"
    ],
    [
        "овсянки на воде",
        "usda:173905"
    ],
    [
        "банана",
        "usda:173944"
    ],
    [
        "бананов",
        "usda:173944"
    ],
    [
        "говяжьего фарша 10%",
        "usda:174030"
    ],
    [
        "говяжьего фарша 10% жира",
        "usda:174030"
    ],
    [
        "говяжьего фарша 20%",
        "usda:174036"
    ],
    [
        "говяжьего фарша 20% жира",
        "usda:174036"
    ],
    [
        "грудки индейки",
        "usda:174515"
    ],
    [
        "лосося",
        "usda:175167"
    ],
    [
        "сёмги",
        "usda:175167"
    ],
    [
        "тилапии",
        "usda:175176"
    ],
    [
        "сырой тилапии",
        "usda:175176"
    ]
]

GENERAL_FORMS = [
    "мясом",
    "курицы",
    "курицу",
    "курятину",
    "курятины",
    "куриного мяса",
    "говядины",
    "говядину",
    "свинины",
    "свинину",
    "индейки",
    "индейку",
    "рыбы",
    "рыбу",
    "рыбного филе",
    "фарша",
    "мясного фарша",
    "смешанного фарша",
    "масла",
    "сыра",
    "овсянки",
    "овсяной каши"
]


@pytest.mark.parametrize("name, food_id", CASE_FORMS)
def test_reviewed_case_form_keeps_the_existing_product_and_normalization(name, food_id):
    for spelling in (name, "  " + name.upper().replace("Ё", "Е") + "  "):
        result = resolve_product(spelling)
        assert result["match_status"] == "matched"
        assert result["product"]["id"] == food_id
        assert result["candidate_ids"] == []
        assert result["product"]["per_100g"] == BY_ID[food_id]["per_100g"]


@pytest.mark.parametrize("name", GENERAL_FORMS)
def test_declined_general_name_still_needs_explicit_choice(name):
    result = estimate([{"name": name, "grams": 100.0}], 1, OpenFoodFactsCatalog())
    row = result["items"][0]
    assert result["complete"] is False
    assert result["per_serving"] is None
    assert row["food_id"] is None and row["product"] is None
    assert row["nutrients"] is None
    assert row["match_status"] == "needs_choice"
    assert row["candidate_ids"] and all(item in BY_ID for item in row["candidate_ids"])


@pytest.mark.parametrize("name", [
    "рис с молоком",
    "варёной гречки с молоком",
    "жареного лосося",
    "говяжьего фарша 15%",
    "говяжьего фарша 5% с добавками",
    "солёного сливочного масла с травами",
    "сырого минтая неизвестного состава",
    "сухих макарон с сыром",
])
def test_state_or_composition_is_not_discarded_to_find_a_partial_match(name):
    result = resolve_product(name)
    assert result["match_status"] == "unknown"
    assert result["product"] is None
    assert result["candidate_ids"] == []


@pytest.mark.parametrize("left, right, left_id, right_id", [
    ("сухого риса", "варёного риса", "usda:168877", "usda:168878"),
    ("сухой гречки", "варёной гречки", "usda:170685", "usda:170686"),
    ("сырых яиц", "варёных яиц", "usda:171287", "usda:173424"),
    ("куриного бедра без кожи", "куриного бедра с кожей", "usda:173627", "usda:172385"),
    ("солёного сливочного масла", "несолёного сливочного масла", "usda:173410", "usda:173430"),
    ("говяжьего фарша 5%", "говяжьего фарша 10%", "usda:171790", "usda:174030"),
    ("говяжьего фарша 10%", "говяжьего фарша 20%", "usda:174030", "usda:174036"),
])
def test_reviewed_case_forms_keep_state_skin_and_fat_distinct(left, right, left_id, right_id):
    assert resolve_product(left)["product"]["id"] == left_id
    assert resolve_product(right)["product"]["id"] == right_id
    assert left_id != right_id


def test_api_accepts_case_forms_without_a_model_or_label_lookup(api_client, monkeypatch):
    def no_network(*_args, **_kwargs):
        pytest.fail("Расчёт словоформ не должен обращаться во внешнюю сеть.")
    monkeypatch.setattr(OpenFoodFactsCatalog, "get", no_network)
    names = ["овсяных хлопьев", "банана", "молока 2%"]
    response = api_client.post("/api/nutrition/estimate", json={
        "items": [{"name": name, "quantity": "100 г"} for name in names],
        "servings": 2,
    })
    assert response.status_code == 200
    result = response.json()
    ids = ["usda:173904", "usda:173944", "usda:172205"]
    assert result["complete"] is True and result["missing"] == []
    assert [row["name"] for row in result["items"]] == names
    assert [row["food_id"] for row in result["items"]] == ids
    expected = round(sum(BY_ID[food_id]["per_100g"]["kcal"] for food_id in ids), 1)
    assert result["total"]["kcal"] == expected
    assert result["per_serving"]["kcal"] == round(expected / 2, 1)


def test_matching_a_case_form_does_not_invent_weight_or_missing_nutrition(api_client):
    response = api_client.post("/api/nutrition/estimate", json={
        "items": [{"name": "овсяных хлопьев"}], "servings": 1,
    })
    assert response.status_code == 200
    result = response.json()
    assert result["items"][0]["match_status"] == "matched"
    assert result["items"][0]["grams"] is None
    assert result["items"][0]["nutrients"] is None
    assert result["complete"] is False and result["per_serving"] is None
    known = api_client.post("/api/nutrition/estimate", json={
        "items": [{"name": "воды", "grams": 100.0}, {"name": "соли", "grams": 1.0}],
        "servings": 1,
    }).json()
    assert known["complete"] is True and known["per_serving"]["kcal"] == 0
    partial = api_client.post("/api/nutrition/estimate", json={
        "items": [{"name": "воды", "grams": 100.0}, {"name": "рыбы", "grams": 100.0}],
        "servings": 1,
    }).json()
    assert partial["complete"] is False and partial["per_serving"] is None
    assert partial["missing"] == ["рыбы"]


def test_declined_general_name_keeps_explicit_choice_when_saved_and_reopened(api_client, db_session):
    account = register(api_client)
    headers = auth(account["access_token"])
    recipe = Recipe(user_id=account["user_id"], mode="from_products", title="Рыба",
                    ingredients=[{"name": "рыбы", "quantity": "100 г"}],
                    steps=[{"instruction": "Приготовьте рыбу.", "duration_minutes": 20}])
    db_session.add(recipe)
    db_session.commit()
    url = f"/api/recipes/{recipe.id}/nutrition"
    initial = api_client.get(url, headers=headers)
    assert initial.status_code == 200
    assert initial.json()["result"]["items"][0]["match_status"] == "needs_choice"
    assert initial.json()["result"]["per_serving"] is None
    body = {"items": [{"name": "рыбы", "quantity": "100 г", "food_id": "usda:171955"}],
            "servings": 2}
    selected = api_client.put(url, headers=headers, json=body)
    assert selected.status_code == 200
    result = selected.json()
    assert result["result"]["complete"] is True
    assert result["result"]["items"][0]["match_status"] == "selected"
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == result
    assert db_session.get(Recipe, recipe.id).ingredients == [{"name": "рыбы", "quantity": "100 г"}]


@pytest.mark.parametrize("name", [
    "варёного яйца", "сухих макарон", "сырого минтая", "говяжьего фарша 5%",
])
def test_nutrition_case_forms_are_not_automatically_imported_into_safety(name):
    assert resolve_product(name)["product"] is not None
    assert canonical_name(name) is None
    assert not check_ingredients([name], ["молоко"]).allowed
