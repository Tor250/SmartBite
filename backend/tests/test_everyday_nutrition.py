"""Повседневные товары: конкретная упаковка, явный выбор и сохранение фактов."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import socket
import urllib.request

import pytest

from app import nutrition, nutrition_api
from app.models import Recipe
from test_api import auth, register


BREAST = 'ru:petelinka-breast-650g'
THIGH = 'ru:petelinka-thigh-800g'
SOUR = 'ru:prostokvashino-sour-15-300g'
BUTTER = 'ru:ekoniva-butter-82-5-180g'
CHEESE = 'ru:brest-russian-cheese-200g'
PASTA = 'ru:makfa-spaghetti-450g'
EXPECTED = {
    BREAST: ((110, 21, 2.5, 0), (220, 42, 5, 0), 650, 'курица'),
    THIGH: ((160, 18, 9, 0), (320, 36, 18, 0), 800, 'курица'),
    SOUR: ((160, 2.5, 15, 3.6), (320, 5, 30, 7.2), 300, 'сметана'),
    BUTTER: ((748, 0.6, 82.5, 0.8), (1496, 1.2, 165, 1.6), 180, 'масло'),
    CHEESE: ((340, 21, 28.5, 0), (680, 42, 57, 0), 200, 'сыр'),
    PASTA: ((342, 12, 1.3, 70.5), (684, 24, 2.6, 141), 450, 'спагетти'),
}
SOURCES = {
    BREAST: 'https://5ka.ru/product/file-petelinka-kurinoe-okhlazhdennoe-650g--3120318/',
    THIGH: 'https://5ka.ru/product/file-bedra-petelinka-kurinoe-bez-kozhi-okhlazhdenn--4435955/',
    SOUR: 'https://5ka.ru/product/smetana-prostokvashino-15-bzmzh-300g--4121592/',
    BUTTER: 'https://5ka.ru/product/maslo-slivochnoe-ekoniva-traditsionnoe-82-5-bzmzh--4135603/',
    CHEESE: 'https://5ka.ru/product/syr-brest-litovsk-rossiyskiy-50-200g--4088836/',
    PASTA: 'https://5ka.ru/product/makarony-makfa-spagetti-450g--46831/',
}
HEADERS = {'X-Nutrition-Catalog': 'russian'}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail('Выбор и пересчёт карточки не должны обращаться к магазину или модели')

    monkeypatch.setattr(nutrition_api.labels, 'get', blocked)
    monkeypatch.setattr(nutrition_api.labels, 'opener', blocked)
    monkeypatch.setattr(nutrition, 'urlopen', blocked)
    monkeypatch.setattr(urllib.request, 'urlopen', blocked)
    monkeypatch.setattr(socket, 'create_connection', blocked)


@pytest.mark.parametrize('food_id', EXPECTED)
def test_reviewed_pack_has_exact_source_values_units_and_integrity(food_id):
    data = json.loads((Path(nutrition.__file__).parent / 'data/russian-retail-nutrition.json').read_text())
    card = next(row for row in data['products'] if row['id'] == food_id)
    per_100g, _, grams, _ = EXPECTED[food_id]
    assert tuple(card[key] for key in nutrition.KEYS) == per_100g
    assert card['source_url'] == SOURCES[food_id]
    assert card['package_grams'] == grams and f'{grams} г' in card['name']
    assert card['nutrient_basis'] == '100g'
    assert card['source_kind'] == 'retailer_product_card'
    assert card['verified_at'] == '2026-12-21' and len(food_id) <= 40
    facts = {key: card[key] for key in ('id', 'name', 'source_url', 'verified_at', 'package_grams',
                                      'nutrient_basis', 'kcal', 'protein', 'fat', 'carbs')}
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    assert hashlib.sha256(encoded).hexdigest() == card['facts_sha256']
    for alias in card['aliases']:
        result = nutrition.resolve_product(alias, prefer_russian=True)
        assert result['match_status'] == 'matched' and result['product']['id'] == food_id


@pytest.mark.parametrize('query,expected', [
    ('курица', {BREAST, THIGH}), ('куриная грудка', {BREAST}),
    ('филе куриного бедра', {THIGH}), ('сметана', {SOUR}), ('масло', {BUTTER}),
    ('сыр', {CHEESE}), ('спагетти', {PASTA}), ('Петелинка', {BREAST, THIGH}),
    ('ЭкоНива', {BUTTER}), ('Makfa', {PASTA}),
])
def test_generic_or_brand_requires_choice_and_russian_candidates_come_first(api_client, query, expected):
    result = api_client.post('/api/nutrition/estimate', headers=HEADERS,
                            json={'items': [{'name': query, 'grams': 200.0}], 'servings': 2})
    assert result.status_code == 200
    value = result.json()
    assert not value['complete'] and value['per_serving'] is None
    item = value['items'][0]
    assert item['match_status'] == 'needs_choice' and item['food_id'] is None
    assert item['nutrients'] is None
    ids = item['candidate_ids']
    assert expected <= set(ids)
    assert ids == [x for x in ids if x.startswith('ru:')] + [x for x in ids if not x.startswith('ru:')]
    catalog = api_client.get('/api/nutrition/catalog', headers=HEADERS, params={'q': query})
    assert catalog.status_code == 200
    rows = catalog.json()
    assert expected <= {row['id'] for row in rows}
    seen_reference = False
    for row in rows:
        if row['id'].startswith('usda:'):
            seen_reference = True
            assert 'запасной' in row['source']
        else:
            assert not seen_reference


@pytest.mark.parametrize('name', [
    'Петелинка филе куриное 500 г', 'Петелинка грудка запечённая 650 г',
    'Петелинка филе бедра с кожей 800 г', 'Петелинка филе бедра без кожи 650 г',
    'Простоквашино сметана 20% 300 г', 'Простоквашино сметана 15% 180 г',
    'ЭкоНива масло сливочное Традиционное 72,5% 180 г',
    'ЭкоНива масло сливочное Традиционное 82,5% 200 г',
    'сыр Брест-Литовск Голландский 45% 200 г', 'сыр Брест-Литовск Российский 50% 400 г',
    'Makfa спагетти варёные 450 г', 'Makfa спагетти 500 г', 'Makfa спагетти с соусом 450 г',
])
def test_unreviewed_variant_does_not_inherit_the_selected_card(name):
    result = nutrition.resolve_product(name, prefer_russian=True)
    assert result['product'] is None
    assert not set(EXPECTED) & set(result['candidate_ids'])


@pytest.mark.parametrize('name', ['куриная грудка запечённая', 'куриное бедро с кожей',
                                  'масло подсолнечное', 'масло оливковое', 'сыр моцарелла'])
def test_other_state_or_kind_keeps_its_existing_reference(name):
    reference = nutrition.resolve_product(name)
    assert reference['product'] is not None
    assert nutrition.resolve_product(name, prefer_russian=True) == reference


@pytest.mark.parametrize('food_id', EXPECTED)
def test_selected_product_uses_entered_mass_not_package_weight(api_client, food_id):
    per_100g, totals, _, name = EXPECTED[food_id]
    payload = {'items': [{'name': name, 'quantity': '1 упаковка', 'food_id': food_id, 'grams': 200.0}],
               'servings': 2}
    result = api_client.post('/api/nutrition/estimate', headers=HEADERS, json=payload)
    assert result.status_code == 200
    value = result.json()
    assert value['complete'] and value['items'][0]['match_status'] == 'selected'
    assert tuple(value['total'][key] for key in nutrition.KEYS) == totals
    assert tuple(value['per_serving'][key] for key in nutrition.KEYS) == per_100g
    assert value['items'][0]['grams'] == 200
    assert value['items'][0]['product']['source_url'] == SOURCES[food_id]
    del payload['items'][0]['grams']
    missing = api_client.post('/api/nutrition/estimate', headers=HEADERS, json=payload).json()
    assert not missing['complete'] and missing['per_serving'] is None
    assert missing['items'][0]['grams'] is None


@pytest.mark.parametrize('food_id', EXPECTED)
def test_legacy_catalog_does_not_add_cards_or_change_its_46_entries(api_client, food_id):
    rows = api_client.get('/api/nutrition/catalog').json()
    assert len(rows) == 46 and food_id not in {row['id'] for row in rows}


@pytest.mark.parametrize('food_id', EXPECTED)
def test_snapshot_survives_catalog_update_removal_and_weight_change_for_only_its_owner(
    api_client, db_session, monkeypatch, food_id,
):
    owner = register(api_client, 'everyday-owner@example.test')
    other = register(api_client, 'everyday-other@example.test')
    per_100g, _, _, name = EXPECTED[food_id]
    recipe = Recipe(user_id=owner['user_id'], mode='preferences', title='Синтетическое блюдо',
                    ingredients=[{'name': name, 'quantity': '200 г'}],
                    steps=[{'instruction': 'Приготовьте по тестовым условиям.'}])
    db_session.add(recipe)
    db_session.commit()
    url = f'/api/recipes/{recipe.id}/nutrition'
    headers = {**HEADERS, **auth(owner['access_token'])}
    payload = {'items': [{'name': name, 'quantity': '200 г', 'food_id': food_id, 'grams': 200.0}],
               'servings': 2}
    response = api_client.put(url, headers=headers, json=payload)
    assert response.status_code == 200
    saved = response.json()
    original_product = saved['result']['items'][0]['product']
    assert original_product['source_url'] == SOURCES[food_id]
    assert tuple(saved['result']['per_serving'][key] for key in nutrition.KEYS) == per_100g
    changed = deepcopy(nutrition.RUSSIAN_BY_ID[food_id])
    changed['per_100g'] = dict(kcal=999, protein=0, fat=0, carbs=0)
    changed['source_url'] = 'https://example.test/changed'
    monkeypatch.setitem(nutrition.RUSSIAN_BY_ID, food_id, changed)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == saved
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == saved
    payload['items'][0]['grams'] = 100.0
    payload['servings'] = 1
    edited = api_client.put(url, headers=headers, json=payload)
    assert edited.status_code == 200
    result = edited.json()['result']
    assert tuple(result['total'][key] for key in nutrition.KEYS) == per_100g
    assert result['items'][0]['product'] == original_product
    assert recipe.ingredients == [{'name': name, 'quantity': '200 г'}]
    stranger = {**HEADERS, **auth(other['access_token'])}
    assert api_client.get(url, headers=stranger).status_code == 404
    assert api_client.put(url, headers=stranger, json=payload).status_code == 404
    assert api_client.get(url, headers=headers).json()['result'] == result


def test_breast_and_thigh_are_separate_and_cheese_percentage_is_not_its_fat_field():
    assert nutrition.RUSSIAN_BY_ID[BREAST]['per_100g'] != nutrition.RUSSIAN_BY_ID[THIGH]['per_100g']
    cheese = nutrition.RUSSIAN_BY_ID[CHEESE]
    assert '50%' in cheese['name'] and cheese['per_100g']['fat'] == 28.5
    assert nutrition.RUSSIAN_BY_ID[CHEESE]['reference_ids'] == []
    assert nutrition.RUSSIAN_BY_ID[SOUR]['reference_ids'] == []
    assert nutrition.RUSSIAN_BY_ID[PASTA]['reference_ids'] == ['usda:169736']
