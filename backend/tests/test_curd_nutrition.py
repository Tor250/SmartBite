"""Разные виды творога выбираются явно и сохраняют собственную пищевую ценность."""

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


REGULAR = 'ru:prostokvashino-curd-5-200g'
SOFT = 'ru:prostokvashino-soft-curd-5-170g'
CRUMBLY = 'ru:prostokvashino-curd-5-290g'
EXPECTED = {
    REGULAR: (117, 15, 5, 3),
    SOFT: (95, 8.6, 5, 4),
    CRUMBLY: (121, 16, 5, 3),
}
HEADERS = {'X-Nutrition-Catalog': 'russian'}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail('Расчёт и сохранение творога не должны делать внешний запрос')

    monkeypatch.setattr(nutrition_api.labels, 'get', blocked)
    monkeypatch.setattr(nutrition_api.labels, 'opener', blocked)
    monkeypatch.setattr(nutrition, 'urlopen', blocked)
    monkeypatch.setattr(urllib.request, 'urlopen', blocked)
    monkeypatch.setattr(socket, 'create_connection', blocked)


@pytest.mark.parametrize('food_id', EXPECTED)
def test_reviewed_curd_card_has_its_own_packaging_source_and_facts(food_id):
    data = json.loads((Path(nutrition.__file__).parent / 'data/russian-retail-nutrition.json').read_text())
    card = next(row for row in data['products'] if row['id'] == food_id)
    assert tuple(card[key] for key in nutrition.KEYS) == EXPECTED[food_id]
    assert card['nutrient_basis'] == '100g'
    assert card['package_grams'] == {REGULAR: 200, SOFT: 170, CRUMBLY: 290}[food_id]
    assert f"{card['package_grams']} г" in card['name']
    assert card['source_url'].startswith('https://5ka.ru/product/')
    assert card['source_kind'] == 'retailer_product_card'
    assert card['verified_at'] == '2026-12-21' and card['reference_ids'] == []
    facts = {key: card[key] for key in ('id', 'name', 'source_url', 'verified_at', 'package_grams',
                                       'nutrient_basis', 'kcal', 'protein', 'fat', 'carbs')}
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    assert hashlib.sha256(encoded).hexdigest() == card['facts_sha256']
    assert 'page_sha256' not in card
    for alias in card['aliases']:
        result = nutrition.resolve_product(alias, prefer_russian=True)
        assert result['match_status'] == 'matched' and result['product']['id'] == food_id


@pytest.mark.parametrize('query', ['творог', 'творог 5%', 'творог Простоквашино'])
def test_general_curd_name_stays_unselected_until_user_chooses_packaging(api_client, query):
    result = api_client.post('/api/nutrition/estimate', headers=HEADERS,
                            json={'items': [{'name': query, 'grams': 200.0}], 'servings': 2})
    assert result.status_code == 200
    value = result.json()
    assert not value['complete'] and value['per_serving'] is None
    item = value['items'][0]
    assert item['match_status'] == 'needs_choice' and item['food_id'] is None
    assert item['nutrients'] is None and set(EXPECTED) <= set(item['candidate_ids'])
    assert item['candidate_ids'][:3] == list(EXPECTED)


@pytest.mark.parametrize('query', [
    'Простоквашино творог 9% 200 г', 'Простоквашино творог 5% 300 г',
    'Простоквашино творог Нежный мягкий 5% 200 г', 'Простоквашино творог зернёный 5% 130 г',
])
def test_unreviewed_variant_does_not_inherit_a_known_package(query):
    result = nutrition.resolve_product(query, prefer_russian=True)
    assert result['product'] is None
    assert not any(food_id in EXPECTED for food_id in result['candidate_ids'])


@pytest.mark.parametrize('query,expected', [
    ('творог', list(EXPECTED)), ('мягкий творог', [SOFT]), ('рассыпчатый творог', [CRUMBLY]),
])
def test_public_search_finds_specific_curd_variants_before_reference(api_client, query, expected):
    result = api_client.get('/api/nutrition/catalog', headers=HEADERS, params={'q': query})
    assert result.status_code == 200
    rows = result.json()
    assert [row['id'] for row in rows if row['id'] in EXPECTED] == expected
    for row in rows:
        if row['id'] in EXPECTED:
            assert tuple(row['per_100g'][key] for key in nutrition.KEYS) == EXPECTED[row['id']]
            assert 'Пятёрочки' in row['source'] and '21.12.2026' in row['source']
            assert row['source_url'] == nutrition.RUSSIAN_BY_ID[row['id']]['source_url']
    reference = api_client.get('/api/nutrition/catalog', params={'q': query})
    assert not any(row['id'] in EXPECTED for row in reference.json())


@pytest.mark.parametrize('food_id,total', [
    (REGULAR, (234, 30, 10, 6)), (SOFT, (190, 17.2, 10, 8)), (CRUMBLY, (242, 32, 10, 6)),
])
def test_user_selected_curd_calculates_only_the_entered_mass(api_client, food_id, total):
    result = api_client.post('/api/nutrition/estimate', headers=HEADERS, json={
        'items': [{'name': 'творог', 'quantity': '1 упаковка', 'food_id': food_id, 'grams': 200.0}],
        'servings': 2,
    })
    assert result.status_code == 200
    value = result.json()
    assert value['complete'] and value['items'][0]['match_status'] == 'selected'
    assert tuple(value['total'][key] for key in nutrition.KEYS) == total
    assert tuple(value['per_serving'][key] for key in nutrition.KEYS) == EXPECTED[food_id]
    without_mass = api_client.post('/api/nutrition/estimate', headers=HEADERS, json={
        'items': [{'name': 'творог', 'quantity': '1 упаковка', 'food_id': food_id}], 'servings': 2,
    }).json()
    assert not without_mass['complete'] and without_mass['per_serving'] is None
    assert without_mass['items'][0]['grams'] is None


@pytest.mark.parametrize('food_id', EXPECTED)
def test_saved_curd_snapshot_survives_reopen_catalog_changes_and_removal(
    api_client, db_session, monkeypatch, food_id,
):
    owner = register(api_client, 'curd-owner@example.test')
    other = register(api_client, 'curd-other@example.test')
    recipe = Recipe(user_id=owner['user_id'], mode='preferences', title='Синтетический творог',
                    ingredients=[{'name': 'творог', 'quantity': '200 г'}],
                    steps=[{'instruction': 'Подайте творог.'}])
    db_session.add(recipe)
    db_session.commit()
    url = f'/api/recipes/{recipe.id}/nutrition'
    headers = {**HEADERS, **auth(owner['access_token'])}
    payload = {'items': [{'name': 'творог', 'quantity': '200 г', 'food_id': food_id, 'grams': 200.0}],
               'servings': 2}
    saved = api_client.put(url, headers=headers, json=payload)
    assert saved.status_code == 200
    initial = saved.json()
    assert tuple(initial['result']['per_serving'][key] for key in nutrition.KEYS) == EXPECTED[food_id]
    original_product = initial['result']['items'][0]['product']
    changed = deepcopy(nutrition.RUSSIAN_BY_ID[food_id])
    changed['per_100g'] = dict(kcal=999, protein=0, fat=0, carbs=0)
    changed['source_url'] = 'https://example.test/changed'
    monkeypatch.setitem(nutrition.RUSSIAN_BY_ID, food_id, changed)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == initial
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == initial
    payload['items'][0]['grams'] = 100.0
    payload['servings'] = 1
    edited = api_client.put(url, headers=headers, json=payload)
    assert edited.status_code == 200
    result = edited.json()['result']
    assert tuple(result['total'][key] for key in nutrition.KEYS) == EXPECTED[food_id]
    assert result['items'][0]['product'] == original_product
    assert recipe.ingredients == [{'name': 'творог', 'quantity': '200 г'}]
    stranger = {**HEADERS, **auth(other['access_token'])}
    assert api_client.get(url, headers=stranger).status_code == 404
    assert api_client.put(url, headers=stranger, json=payload).status_code == 404
    assert api_client.get(url, headers=headers).json()['result'] == result


def test_switching_curd_variant_replaces_its_facts_without_changing_original_ingredients(api_client, db_session):
    owner = register(api_client, 'curd-switch@example.test')
    recipe = Recipe(user_id=owner['user_id'], mode='preferences', title='Синтетический творог',
                    ingredients=[{'name': 'творог', 'quantity': '200 г'}],
                    steps=[{'instruction': 'Подайте творог.'}])
    db_session.add(recipe)
    db_session.commit()
    headers = {**HEADERS, **auth(owner['access_token'])}
    url = f'/api/recipes/{recipe.id}/nutrition'
    sources = []
    for food_id in (REGULAR, SOFT, CRUMBLY, REGULAR):
        response = api_client.put(url, headers=headers, json={
            'items': [{'name': 'творог', 'quantity': '200 г', 'food_id': food_id, 'grams': 100.0}],
            'servings': 1,
        })
        assert response.status_code == 200
        saved = response.json()
        assert saved['items'][0]['food_id'] == food_id
        assert tuple(saved['result']['total'][key] for key in nutrition.KEYS) == EXPECTED[food_id]
        sources.append(saved['result']['items'][0]['product']['source_url'])
        db_session.expire_all()
        assert api_client.get(url, headers=headers).json() == saved
    assert len(set(sources[:3])) == 3 and sources[0] == sources[-1]
    assert recipe.ingredients == [{'name': 'творог', 'quantity': '200 г'}]
