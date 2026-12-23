"""Порядок личной библиотеки до пагинации: неизвестное, ноль и разные владельцы."""
from datetime import datetime, timezone

import pytest

from app.recipe_library import library_order
from test_library_macronutrients import macro_library as macro_library


SORTS = {
    "newest": [6, 5, 4, 3, 2, 1, 0],
    "oldest": [0, 1, 2, 3, 4, 5, 6],
    "time_asc": [6, 5, 1, 2, 0, 4, 3],
    "difficulty_asc": [0, 6, 1, 4, 3, 5, 2],
    "kcal_asc": [6, 4, 2, 1, 0, 5, 3],
    "protein_desc": [1, 0, 2, 6, 5, 4, 3],
}


@pytest.fixture
def sortable(api_client, macro_library, db_session):
    headers, records = macro_library
    minutes = [30, 10, 20, None, None, 10, 5]
    estimates = [4, 3, None, 1, 4, None, 2]
    for index, recipe in enumerate(records[:7]):
        recipe.created_at = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
        recipe.preparation_time_minutes = minutes[index]
        recipe.estimated_difficulty = estimates[index]
    records[0].personal_difficulty = 1
    records[3].personal_difficulty = 5
    db_session.commit()
    return headers, records


def page(client, headers, **params):
    response = client.get("/api/recipes/page", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("sort", SORTS)
def test_sorting_precedes_pagination_and_keeps_stable_ties(api_client, sortable, sort):
    headers, records = sortable
    expected = [records[index].id for index in SORTS[sort]]
    result = page(api_client, headers[0], sort=sort)
    assert [row["id"] for row in result["items"]] == expected
    assert result["total"] == 7
    pages = [page(api_client, headers[0], sort=sort, page=number, page_size=2)
             for number in range(1, 5)]
    assert [row["id"] for batch in pages for row in batch["items"]] == expected
    assert all(batch["total"] == 7 and batch["pages"] == 4 for batch in pages)
    repeated = page(api_client, headers[0], sort=sort, page=2, page_size=2)
    assert [row["id"] for row in repeated["items"]] == expected[2:4]
    foreign = page(api_client, headers[1], sort=sort)
    assert [row["id"] for row in foreign["items"]] == [records[7].id]


def test_default_order_is_preserved_and_sort_does_not_change_filters(api_client, sortable):
    headers, records = sortable
    assert page(api_client, headers[0]) == page(api_client, headers[0], sort="newest")
    conditions = dict(kind="saved", q="Синтетический рис", taste="high",
                      protein_min=20, protein_max=20, kcal_min=120, kcal_max=120,
                      time_max=30, page_size=1, sort="time_asc")
    first = page(api_client, headers[0], **conditions)
    second = page(api_client, headers[0], **conditions, page=2)
    assert first["total"] == second["total"] == first["pages"] == 2
    assert [first["items"][0]["id"], second["items"][0]["id"]] == [records[1].id, records[0].id]
    assert page(api_client, headers[0], sort="protein_desc", kcal_state="unknown")["total"] == 2


def test_sort_uses_updated_personal_score_and_saved_nutrition(api_client, sortable):
    headers, records = sortable
    update = api_client.put(f"/api/recipes/{records[6].id}/difficulty", headers=headers[0],
                            json={"personal_difficulty": 1})
    assert update.status_code == 200
    order = page(api_client, headers[0], sort="difficulty_asc")
    assert [row["id"] for row in order["items"][:2]] == [records[6].id, records[0].id]
    body = {"servings": 1, "items": [{"name": "рис", "quantity": None, "grams": 100,
        "label": {"name": "Новая своя этикетка", "kcal": 300, "protein": 30, "fat": 10, "carbs": 20}}]}
    response = api_client.put(f"/api/recipes/{records[6].id}/nutrition", headers=headers[0], json=body)
    assert response.status_code == 200
    assert page(api_client, headers[0], sort="protein_desc")["items"][0]["id"] == records[6].id
    body["items"][0]["grams"] = None
    assert api_client.put(f"/api/recipes/{records[6].id}/nutrition", headers=headers[0], json=body).status_code == 200
    assert page(api_client, headers[0], sort="protein_desc")["items"][-1]["id"] == records[3].id
    assert page(api_client, headers[0], sort="protein_desc")["items"][3]["id"] == records[6].id


def test_unknown_order_is_rejected_without_access_to_another_library(api_client, sortable):
    headers, _ = sortable
    for value in ("", "TIME_ASC", "rating", "created_at desc", "protein_desc;delete", "null"):
        assert api_client.get("/api/recipes/page", headers=headers[0], params={"sort": value}).status_code == 422
    assert api_client.get("/api/recipes/page?sort=oldest").status_code == 401
    for value in (None, True, 4, [], "invalid"):
        with pytest.raises(ValueError):
            library_order(value)
